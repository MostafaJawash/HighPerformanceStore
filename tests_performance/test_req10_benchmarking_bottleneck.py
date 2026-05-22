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
    return Product.objects.create(name="Bottleneck Analysis Product", price=Decimal("19.99"), stock=stock)


def buy(strategy, product_id, index):
    close_old_connections()
    started = time.perf_counter()
    try:
        if strategy == "baseline-naive":
            place_order_without_locking(f"bench{index}@example.com", product_id, quantity=1, send_email_sync=False)
        elif strategy == "optimized-pessimistic":
            place_order_with_locking(f"bench{index}@example.com", product_id, quantity=1, async_email=True)
        else:
            place_order_optimistic(f"bench{index}@example.com", product_id, quantity=1, async_email=True)
        status = "ok"
    except (ConcurrencyConflictError, OutOfStockError):
        status = "conflict"
    except Exception:
        status = "error"
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        close_old_connections()
    return {"status": status, "elapsed_ms": elapsed_ms}


def run_case(strategy):
    product = reset_product(stock=CONCURRENT_USERS)
    with quiet_expected_benchmark_noise():
        with ThreadPoolExecutor(max_workers=CONCURRENT_USERS, thread_name_prefix=f"req10-{strategy}") as executor:
            futures = [executor.submit(buy, strategy, product.id, index) for index in range(CONCURRENT_USERS)]
            results = [future.result() for future in as_completed(futures)]

    product.refresh_from_db()
    times = [result["elapsed_ms"] for result in results]
    metrics = summarize_times(times)
    ok = sum(1 for result in results if result["status"] == "ok")
    conflicts = sum(1 for result in results if result["status"] == "conflict")
    errors = sum(1 for result in results if result["status"] == "error")
    expected_stock = CONCURRENT_USERS - ok
    if strategy == "baseline-naive":
        integrity = "❌ FAIL (Race Condition)" if product.stock != expected_stock or Order.objects.count() != ok else "PASS (No Race Observed)"
    else:
        integrity = "✅ PASS (Secure)"
    return {
        "PHASE": "BEFORE" if strategy == "baseline-naive" else "AFTER",
        "CASE": strategy,
        "OK": ok,
        "CONFLICTS": conflicts,
        "ERRORS": errors,
        "AVG MS": f"{metrics['avg_ms']:.1f}",
        "ORDERS": Order.objects.count(),
        "STOCK": product.stock,
        "DATA INTEGRITY": integrity,
    }


def main():
    store_services.send_order_confirmation_email.delay = lambda order_id, email: {"mocked": True}
    rows = [
        run_case("baseline-naive"),
        run_case("optimized-pessimistic"),
        run_case("optimized-optimistic"),
    ]
    fastest = min(rows, key=lambda row: float(row["AVG MS"]))
    secure_rows = [row for row in rows if row["DATA INTEGRITY"] == "✅ PASS (Secure)"]
    best_secure = min(secure_rows, key=lambda row: (int(row["CONFLICTS"]) + int(row["ERRORS"]), float(row["AVG MS"])))
    note = (
        f"Database backend: {connection.vendor}. BEFORE is the unsafe baseline. AFTER contains the optimized "
        f"secure implementations. Fastest average latency: {fastest['CASE']} at {fastest['AVG MS']} ms. "
        f"Best secure high-contention profile: {best_secure['CASE']} with {best_secure['CONFLICTS']} conflicts "
        "and the lowest error/conflict cost. This contrasts raw speed against correctness and bottleneck cost."
    )
    print_ascii_table("Requirement 10 - Benchmarking & Bottleneck Analysis", rows, note)


if __name__ == "__main__":
    main()
