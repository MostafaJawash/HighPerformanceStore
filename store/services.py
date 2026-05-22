import json
import logging
import math
import os
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal
from itertools import islice

from django.conf import settings
from django.db import close_old_connections, transaction
from django.db.models import F, Sum
from django.utils import timezone
from redis import Redis
from redis.exceptions import RedisError

from .decorators import log_execution_time
from .models import Cart, CartItem, DailyReport, Order, OrderItem, Product
from .tasks import send_order_confirmation_email

MAX_WORKERS = getattr(settings, "THREAD_POOL_MAX_WORKERS", (os.cpu_count() or 4) + 1)
_invoice_pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="invoice-pool")
logger = logging.getLogger(__name__)
_redis_client = None

PRODUCT_CACHE_TTL_SECONDS = getattr(settings, "PRODUCT_CACHE_TTL_SECONDS", 300)
PRODUCT_CACHE_KEY = "store:product:{product_id}"
TOP_SELLING_CACHE_KEY = "store:products:top-selling:{limit}"


class OutOfStockError(ValueError):
    pass


class EmptyCartError(ValueError):
    pass


class InvalidOrderStateError(ValueError):
    pass


class ConcurrencyConflictError(RuntimeError):
    pass


class PaymentValidationError(ValueError):
    pass


def _get_redis_client():
    global _redis_client
    if _redis_client is None:
        _redis_client = Redis.from_url(
            settings.PRODUCT_CACHE_REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=0.2,
            socket_timeout=0.2,
        )
    return _redis_client


def _cache_get_json(key):
    try:
        payload = _get_redis_client().get(key)
        return json.loads(payload) if payload else None
    except (RedisError, json.JSONDecodeError) as exc:
        logger.warning("Product cache read failed for %s: %s", key, exc)
        return None


def _cache_set_json(key, value, ttl=PRODUCT_CACHE_TTL_SECONDS):
    try:
        _get_redis_client().setex(key, ttl, json.dumps(value, default=str))
    except (RedisError, TypeError) as exc:
        logger.warning("Product cache write failed for %s: %s", key, exc)


def _serialize_product(product):
    return {
        "id": product.id,
        "name": product.name,
        "price": str(product.price),
        "stock": product.stock,
        "version": product.version,
        "updated_at": product.updated_at.isoformat() if product.updated_at else None,
    }


def invalidate_product_cache(product_id=None):
    try:
        redis_client = _get_redis_client()
        if product_id is not None:
            redis_client.delete(PRODUCT_CACHE_KEY.format(product_id=product_id))
        for key in redis_client.scan_iter(TOP_SELLING_CACHE_KEY.format(limit="*")):
            redis_client.delete(key)
    except RedisError as exc:
        logger.warning("Product cache invalidation failed: %s", exc)


def _invalidate_product_cache_on_commit(product_id):
    transaction.on_commit(lambda: invalidate_product_cache(product_id), using="default")


@log_execution_time("catalog_product_naive_db_read")
def get_product_naive(product_id):
    return _serialize_product(Product.objects.get(pk=product_id))


@log_execution_time("catalog_product_cache_aside")
def get_product_cached(product_id):
    key = PRODUCT_CACHE_KEY.format(product_id=product_id)
    cached = _cache_get_json(key)
    if cached is not None:
        cached["cache"] = "hit"
        return cached

    product = _serialize_product(Product.objects.get(pk=product_id))
    product["cache"] = "miss"
    _cache_set_json(key, product)
    return product


@log_execution_time("top_selling_products_naive_db_read")
def get_top_selling_products_naive(limit=10):
    rows = (
        Product.objects.annotate(units_sold=Sum("order_items__quantity"))
        .order_by(F("units_sold").desc(nulls_last=True), "id")[:limit]
    )
    return [
        {**_serialize_product(product), "units_sold": product.units_sold or 0}
        for product in rows
    ]


@log_execution_time("top_selling_products_cache_aside")
def get_top_selling_products_cached(limit=10):
    key = TOP_SELLING_CACHE_KEY.format(limit=limit)
    cached = _cache_get_json(key)
    if cached is not None:
        return {"cache": "hit", "results": cached}

    products = get_top_selling_products_naive(limit=limit)
    _cache_set_json(key, products)
    return {"cache": "miss", "results": products}


def _create_order_locked(customer_email, product_quantities, user=None, status=Order.STATUS_PAID):
    product_ids = [product_id for product_id, _ in product_quantities]
    products = {
        product.id: product
        for product in Product.objects.select_for_update().filter(id__in=product_ids).order_by("id")
    }

    for product_id, quantity in product_quantities:
        product = products.get(product_id)
        if product is None:
            raise Product.DoesNotExist(f"Product {product_id} does not exist")
        if product.stock < quantity:
            raise OutOfStockError(f"Not enough stock for {product.name}")

    order = Order.objects.create(user=user, customer_email=customer_email, status=status)
    total = Decimal("0")
    order_items = []

    for product_id, quantity in product_quantities:
        product = products[product_id]
        product.stock -= quantity
        product.version += 1
        product.save(update_fields=["stock", "version", "updated_at"])
        _invalidate_product_cache_on_commit(product.id)
        total += product.price * quantity
        order_items.append(
            OrderItem(order=order, product=product, quantity=quantity, unit_price=product.price)
        )

    OrderItem.objects.bulk_create(order_items)
    order.total = total
    order.save(update_fields=["total"])
    return order


@log_execution_time("unsafe_order_without_locking")
def place_order_without_locking(customer_email, product_id, quantity=1, send_email_sync=True, user=None):
    """Baseline: vulnerable read-modify-write flow with no transaction lock."""
    product = Product.objects.get(pk=product_id)
    if product.stock < quantity:
        raise OutOfStockError("Not enough stock")

    # Widens the race window so the benchmark can reveal lost updates reliably.
    time.sleep(0.02)
    product.stock -= quantity
    product.version += 1
    product.save(update_fields=["stock", "version", "updated_at"])
    _invalidate_product_cache_on_commit(product.id)

    order = Order.objects.create(user=user, customer_email=customer_email, status=Order.STATUS_PAID)
    OrderItem.objects.create(order=order, product=product, quantity=quantity, unit_price=product.price)
    order.total = product.price * quantity
    order.save(update_fields=["total"])

    if send_email_sync:
        send_order_confirmation_sync(order)
    return order


@log_execution_time("safe_order_with_pessimistic_locking")
def place_order_with_locking(customer_email, product_id, quantity=1, async_email=True, user=None, order_status=Order.STATUS_PAID):
    """Solution: transaction + SELECT FOR UPDATE prevents overselling under concurrency."""
    with transaction.atomic(using="default"):
        order = _create_order_locked(
            customer_email=customer_email,
            product_quantities=[(product_id, quantity)],
            user=user,
            status=order_status,
        )
        if async_email:
            transaction.on_commit(
                lambda: send_order_confirmation_email.delay(order.id, order.customer_email),
                using="default",
            )
    if not async_email:
        send_order_confirmation_sync(order)
    return order


@log_execution_time("safe_order_with_optimistic_concurrency")
def place_order_optimistic(customer_email, product_id, quantity=1, async_email=True, user=None, max_retries=3):
    for attempt in range(1, max_retries + 1):
        conflicted = False
        with transaction.atomic(using="default"):
            product = Product.objects.only("id", "name", "price", "stock", "version").get(pk=product_id)
            if product.stock < quantity:
                raise OutOfStockError(f"Not enough stock for {product.name}")

            rows_updated = Product.objects.filter(
                id=product_id,
                version=product.version,
                stock__gte=quantity,
            ).update(
                stock=F("stock") - quantity,
                version=F("version") + 1,
                updated_at=timezone.now(),
            )

            if rows_updated == 0:
                conflicted = True
            else:
                order = Order.objects.create(user=user, customer_email=customer_email, status=Order.STATUS_PAID)
                OrderItem.objects.create(order=order, product_id=product.id, quantity=quantity, unit_price=product.price)
                order.total = product.price * quantity
                order.save(update_fields=["total"])
                _invalidate_product_cache_on_commit(product.id)
                if async_email:
                    transaction.on_commit(
                        lambda order_id=order.id, email=order.customer_email: send_order_confirmation_email.delay(order_id, email),
                        using="default",
                    )
                else:
                    transaction.on_commit(lambda order=order: send_order_confirmation_sync(order), using="default")
                return order
        if conflicted:
            time.sleep(0.005 * attempt)
    raise ConcurrencyConflictError(f"Optimistic stock update conflicted after {max_retries} retries")


def get_or_create_cart(user):
    cart, _ = Cart.objects.get_or_create(user=user)
    return cart


def add_cart_item(user, product_id, quantity):
    if quantity <= 0:
        raise ValueError("Quantity must be greater than zero")
    cart = get_or_create_cart(user)
    product = Product.objects.get(pk=product_id)
    if product.stock < quantity:
        raise OutOfStockError(f"Only {product.stock} units available for {product.name}")
    item, created = CartItem.objects.get_or_create(
        cart=cart,
        product=product,
        defaults={"quantity": quantity},
    )
    if not created:
        raise ValueError("Product is already in the cart")
    return item


def update_cart_item(user, product_id, quantity):
    if quantity <= 0:
        raise ValueError("Quantity must be greater than zero")
    cart = get_or_create_cart(user)
    item = CartItem.objects.select_related("product").get(cart=cart, product_id=product_id)
    if item.product.stock < quantity:
        raise OutOfStockError(f"Only {item.product.stock} units available for {item.product.name}")
    item.quantity = quantity
    item.save(update_fields=["quantity", "updated_at"])
    return item


def remove_cart_item(user, product_id):
    cart = get_or_create_cart(user)
    deleted, _ = CartItem.objects.filter(cart=cart, product_id=product_id).delete()
    return deleted > 0


@log_execution_time("checkout_cart_with_pessimistic_locking")
def create_order_from_cart(user):
    return checkout_cart_atomic(user=user, async_email=False, payment_should_fail=False, order_status=Order.STATUS_PENDING)


@log_execution_time("payment_gateway_mock")
def validate_payment_mock(user, amount=None, should_fail=False):
    if should_fail:
        raise PaymentValidationError("Payment gateway rejected the transaction")
    return {"approved": True, "user_id": user.id, "amount": str(amount) if amount is not None else None}


@log_execution_time("checkout_cart_acid_transaction")
def checkout_cart_atomic(user, async_email=True, payment_should_fail=False, order_status=Order.STATUS_PAID):
    cart = get_or_create_cart(user)
    items = list(cart.items.select_related("product").order_by("product_id"))
    if not items:
        raise EmptyCartError("Cannot create an order from an empty cart")

    customer_email = user.email or f"{user.username}@example.com"
    product_quantities = [(item.product_id, item.quantity) for item in items]
    with transaction.atomic(using="default"):
        expected_total = sum(item.product.price * item.quantity for item in items)
        validate_payment_mock(user, amount=expected_total, should_fail=payment_should_fail)
        order = _create_order_locked(
            customer_email=customer_email,
            product_quantities=product_quantities,
            user=user,
            status=order_status,
        )
        cart.items.all().delete()
        if order.status == Order.STATUS_PAID and async_email:
            transaction.on_commit(
                lambda: send_order_confirmation_email.delay(order.id, order.customer_email),
                using="default",
            )
    return order


@log_execution_time("fake_payment")
def pay_order(order, async_email=True):
    with transaction.atomic(using="default"):
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status != Order.STATUS_PENDING:
            raise InvalidOrderStateError("Only pending orders can be paid")
        order.status = Order.STATUS_PAID
        order.save(update_fields=["status"])
        if async_email:
            transaction.on_commit(
                lambda: send_order_confirmation_email.delay(order.id, order.customer_email),
                using="default",
            )
        else:
            transaction.on_commit(lambda: send_order_confirmation_sync(order), using="default")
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


def _empty_sales_bucket():
    return {"quantity": 0, "revenue": Decimal("0")}


def _merge_sales_totals(target, source):
    for product_id, totals in source.items():
        target[product_id]["quantity"] += totals["quantity"]
        target[product_id]["revenue"] += totals["revenue"]
    return target


def _persist_daily_reports(totals, report_date):
    reports = []
    for product_id, values in totals.items():
        report, _ = DailyReport.objects.update_or_create(
            product_id=product_id,
            date=report_date,
            defaults={
                "total_quantity_sold": values["quantity"],
                "total_revenue": values["revenue"].quantize(Decimal("0.01")),
            },
        )
        reports.append(report)
    return reports


def _sales_audit_queryset():
    since = timezone.now() - timezone.timedelta(hours=24)
    return OrderItem.objects.filter(order__created_at__gte=since)


@log_execution_time("daily_sales_audit_naive_loop")
def audit_sales_naive(report_date=None):
    report_date = report_date or timezone.localdate()
    records_processed = 0
    for item in _sales_audit_queryset().iterator(chunk_size=1000):
        records_processed += 1
        report, _ = DailyReport.objects.get_or_create(
            product_id=item.product_id,
            date=report_date,
            defaults={"total_quantity_sold": 0, "total_revenue": Decimal("0")},
        )
        report.total_quantity_sold += item.quantity
        report.total_revenue = (report.total_revenue + item.unit_price * item.quantity).quantize(Decimal("0.01"))
        report.save(update_fields=["total_quantity_sold", "total_revenue", "updated_at"])
    return {
        "records_processed": records_processed,
        "units_sold": sum(DailyReport.objects.filter(date=report_date).values_list("total_quantity_sold", flat=True)),
        "reports_updated": DailyReport.objects.filter(date=report_date).count(),
    }


def _daily_sales_audit_worker(order_item_ids):
    close_old_connections()
    totals = defaultdict(_empty_sales_bucket)
    items = OrderItem.objects.filter(id__in=order_item_ids).values("product_id", "quantity", "unit_price")
    for item in items:
        totals[item["product_id"]]["quantity"] += item["quantity"]
        totals[item["product_id"]]["revenue"] += item["unit_price"] * item["quantity"]
    close_old_connections()
    return {"records_processed": len(order_item_ids), "totals": totals}


@log_execution_time("daily_sales_audit_parallel_chunked")
def audit_daily_sales_parallel(batch_size=1000, workers=None, report_date=None):
    report_date = report_date or timezone.localdate()
    batch_size = batch_size or settings.BATCH_SIZE
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    ids = _sales_audit_queryset().order_by("id").values_list("id", flat=True)
    id_batches = list(chunks(ids, batch_size))

    results = []
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sales-audit") as executor:
        futures = [executor.submit(_daily_sales_audit_worker, batch) for batch in id_batches]
        for future in as_completed(futures):
            results.append(future.result())

    totals = defaultdict(_empty_sales_bucket)
    records_processed = 0
    for result in results:
        records_processed += result["records_processed"]
        _merge_sales_totals(totals, result["totals"])
    reports = _persist_daily_reports(totals, report_date)
    return {
        "records_processed": records_processed,
        "units_sold": sum(values["quantity"] for values in totals.values()),
        "reports_updated": len(reports),
    }
