import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from itertools import islice

from django.conf import settings
from django.db import close_old_connections, transaction

from .decorators import log_execution_time
from .models import Order, OrderItem, Product
from .tasks import send_order_confirmation_email

MAX_WORKERS = getattr(settings, "THREAD_POOL_MAX_WORKERS", (os.cpu_count() or 4) + 1)
_invoice_pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="invoice-pool")


class OutOfStockError(ValueError):
    pass


@log_execution_time("unsafe_order_without_locking")
def place_order_without_locking(customer_email, product_id, quantity=1, send_email_sync=True):
    """Baseline: vulnerable read-modify-write flow with no transaction lock."""
    product = Product.objects.get(pk=product_id)
    if product.stock < quantity:
        raise OutOfStockError("Not enough stock")

    # Widens the race window so the benchmark can reveal lost updates reliably.
    time.sleep(0.02)
    product.stock -= quantity
    product.save(update_fields=["stock", "updated_at"])

    order = Order.objects.create(customer_email=customer_email, status=Order.STATUS_PAID)
    OrderItem.objects.create(order=order, product=product, quantity=quantity, unit_price=product.price)
    order.total = product.price * quantity
    order.save(update_fields=["total"])

    if send_email_sync:
        send_order_confirmation_sync(order)
    return order


@log_execution_time("safe_order_with_pessimistic_locking")
def place_order_with_locking(customer_email, product_id, quantity=1, async_email=True):
    """Solution: transaction + SELECT FOR UPDATE prevents overselling under concurrency."""
    with transaction.atomic():
        product = Product.objects.select_for_update().get(pk=product_id)
        if product.stock < quantity:
            raise OutOfStockError("Not enough stock")
        product.stock -= quantity
        product.save(update_fields=["stock", "updated_at"])

        order = Order.objects.create(customer_email=customer_email, status=Order.STATUS_PAID)
        OrderItem.objects.create(order=order, product=product, quantity=quantity, unit_price=product.price)
        order.total = product.price * quantity
        order.save(update_fields=["total"])

    if async_email:
        send_order_confirmation_email.delay(order.id, order.customer_email)
    else:
        send_order_confirmation_sync(order)
    return order


@log_execution_time("sync_email_baseline")
def send_order_confirmation_sync(order):
    time.sleep(3)
    return {"order_id": order.id, "email": order.customer_email}


def cpu_intensive_invoice(order_id, rounds=250_000):
    """Deterministic CPU-heavy placeholder for PDF generation/encryption."""
    close_old_connections()
    checksum = 0
    for i in range(rounds):
        checksum = (checksum + int(math.sqrt(i * i + order_id + 17))) % 1_000_003
    return {"order_id": order_id, "checksum": checksum}


@log_execution_time("invoice_unbounded_baseline")
def generate_invoice_unbounded(order_id):
    return cpu_intensive_invoice(order_id)


@log_execution_time("invoice_thread_pool_limited")
def submit_invoice_to_pool(order_id):
    return _invoice_pool.submit(cpu_intensive_invoice, order_id)


def chunks(iterable, size):
    iterator = iter(iterable)
    while True:
        chunk = list(islice(iterator, size))
        if not chunk:
            return
        yield chunk


@log_execution_time("batch_price_update_naive_loop")
def update_prices_naive(percentage):
    multiplier = Decimal("1") + (Decimal(percentage) / Decimal("100"))
    count = 0
    for product in Product.objects.all().iterator():
        product.price = (product.price * multiplier).quantize(Decimal("0.01"))
        product.save(update_fields=["price", "updated_at"])
        count += 1
    return count


def _price_update_worker(product_ids, percentage):
    close_old_connections()
    multiplier = Decimal("1") + (Decimal(str(percentage)) / Decimal("100"))
    products = list(Product.objects.filter(id__in=product_ids))
    for product in products:
        product.price = (product.price * multiplier).quantize(Decimal("0.01"))
    Product.objects.bulk_update(products, ["price"], batch_size=len(products) or 1)
    return len(products)


@log_execution_time("batch_price_update_parallel_bulk")
def update_prices_parallel_bulk(percentage, batch_size=None, workers=None):
    from joblib import Parallel, delayed

    batch_size = batch_size or settings.BATCH_SIZE
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    ids = Product.objects.order_by("id").values_list("id", flat=True)
    id_batches = list(chunks(ids, batch_size))
    results = Parallel(n_jobs=workers, backend="threading")(
        delayed(_price_update_worker)(batch, percentage) for batch in id_batches
    )
    return sum(results)
