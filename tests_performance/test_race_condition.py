from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal

from tests_performance.utils import print_dependency_hint, setup_django, timer

try:
    setup_django()
    from django.db import connection, close_old_connections
    from store.models import Order, Product
    from store.services import OutOfStockError, place_order_with_locking, place_order_without_locking
except ModuleNotFoundError as exc:
    print_dependency_hint(exc)
    raise SystemExit(1)


def reset_product(stock=20):
    Order.objects.all().delete()
    Product.objects.all().delete()
    return Product.objects.create(name="Race Condition Chocolate", price=Decimal("9.99"), stock=stock)


def buy(service, product_id, index):
    close_old_connections()
    try:
        service(f"buyer{index}@example.com", product_id, quantity=1, **({"async_email": False} if service == place_order_with_locking else {"send_email_sync": False}))
        return "ok"
    except (OutOfStockError, Exception) as exc:
        return type(exc).__name__
    finally:
        close_old_connections()


def run_case(label, service):
    product = reset_product(stock=20)
    barrier = threading.Barrier(20)

    def worker(i):
        barrier.wait()
        return buy(service, product.id, i)

    with timer(label):
        with ThreadPoolExecutor(max_workers=20) as executor:
            results = list(as_completed([executor.submit(worker, i) for i in range(20)]))
            outcomes = [future.result() for future in results]

    product.refresh_from_db()
    sold = outcomes.count("ok")
    print(f"{label}: sold={sold}, final_stock={product.stock}, outcomes={dict((x, outcomes.count(x)) for x in set(outcomes))}")


if __name__ == "__main__":
    if connection.vendor == "sqlite":
        print("Note: SQLite serializes many writes. PostgreSQL/MySQL show SELECT FOR UPDATE behavior more realistically.")
    run_case("BEFORE no lock", place_order_without_locking)
    run_case("AFTER select_for_update", place_order_with_locking)



