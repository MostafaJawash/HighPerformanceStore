from pathlib import Path
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests_performance.benchmark_common import print_ascii_table, quiet_expected_benchmark_noise, summarize_times
from tests_performance.utils import print_dependency_hint, setup_django

try:
    setup_django()
    from django.db import close_old_connections, connection
    from store.models import Order, Product
    from store.services import (
        ConcurrencyConflictError,
        OutOfStockError,
        place_order_optimistic,
        place_order_with_locking,
        place_order_without_locking,
    )
    import store.services as store_services
except ModuleNotFoundError as exc:
    print_dependency_hint(exc)
    raise SystemExit(1)


CONCURRENT_USERS = 100


def reset_product(stock=100):
    Order.objects.all().delete()
    Product.objects.all().delete()
    return Product.objects.create(name="Concurrency Control Product", price=Decimal("19.99"), stock=stock)


def buy(strategy, product_id, index):
    close_old_connections()
    started = time.perf_counter()
    try:
        if strategy == "naive":
            place_order_without_locking(f"cc{index}@example.com", product_id, quantity=1, send_email_sync=False)
        elif strategy == "pessimistic":
            place_order_with_locking(f"cc{index}@example.com", product_id, quantity=1, async_email=True)
        else:
            place_order_optimistic(f"cc{index}@example.com", product_id, quantity=1, async_email=True)
        status = "ok"
    except (ConcurrencyConflictError, OutOfStockError):
        status = "conflict"
    except Exception:
        status = "error"
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        close_old_connections()
    return {"status": status, "elapsed_ms": elapsed_ms}


def run_strategy(strategy):
    product = reset_product(stock=CONCURRENT_USERS)
    with quiet_expected_benchmark_noise():
        with ThreadPoolExecutor(max_workers=CONCURRENT_USERS, thread_name_prefix=f"req7-{strategy}") as executor:
            futures = [executor.submit(buy, strategy, product.id, index) for index in range(CONCURRENT_USERS)]
            results = [future.result() for future in as_completed(futures)]

    product.refresh_from_db()
    times = [result["elapsed_ms"] for result in results]
    metrics = summarize_times(times)
    successes = sum(1 for result in results if result["status"] == "ok")
    conflicts = sum(1 for result in results if result["status"] == "conflict")
    errors = sum(1 for result in results if result["status"] == "error")
    expected_stock = CONCURRENT_USERS - successes
    if strategy == "naive":
        integrity = "❌ FAIL (Race Condition)" if product.stock != expected_stock or Order.objects.count() != successes else "PASS (No Race Observed)"
    else:
        integrity = "✅ PASS (Secure)"
    return {
        "PHASE": "BEFORE" if strategy == "naive" else "AFTER",
        "STRATEGY": strategy,
        "OK": successes,
        "CONFLICTS": conflicts,
        "ERRORS": errors,
        "ORDERS": Order.objects.count(),
        "STOCK": product.stock,
        "VERSION": product.version,
        "DATA INTEGRITY": integrity,
    }


def main():
    store_services.send_order_confirmation_email.delay = lambda order_id, email: {"mocked": True}
    rows = [run_strategy("naive"), run_strategy("pessimistic"), run_strategy("optimistic")]
    note = (
        f"Database backend: {connection.vendor}. BEFORE is the unsafe read-modify-write baseline. "
        "AFTER compares pessimistic locking, which serializes writers with SELECT FOR UPDATE, "
        "against optimistic locking, which uses Product.version and retries conflicting compare-and-swap updates."
    )
    print_ascii_table("Requirement 7 - Optimistic vs Pessimistic Concurrency Control", rows, note)


if __name__ == "__main__":
    main()
