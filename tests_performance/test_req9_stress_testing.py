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
    from django.contrib.auth import get_user_model
    from django.db import close_old_connections, connection
    from redis.exceptions import RedisError, TimeoutError as RedisTimeoutError
    from rest_framework.test import APIClient
    from store.models import Order, Product
    from store.services import ConcurrencyConflictError
    import store.services as store_services
except ModuleNotFoundError as exc:
    print_dependency_hint(exc)
    raise SystemExit(1)


ENDPOINT = "/api/orders/place/"
CONCURRENT_USERS = 100


def reset_case(stock=100):
    Order.objects.all().delete()
    Product.objects.all().delete()
    product = Product.objects.create(name="Stress Test Product", price=Decimal("19.99"), stock=stock)
    User = get_user_model()
    user, _ = User.objects.get_or_create(username="stress-user", defaults={"email": "stress@example.com"})
    return product, user


def post_order(user, product_id, index, strategy):
    close_old_connections()
    client = APIClient()
    client.force_authenticate(user=user)
    payload = {
        "customer_email": f"stress{index}@example.com",
        "product_id": product_id,
        "quantity": 1,
        "safe": strategy != "naive",
        "concurrency_strategy": strategy,
        "async_email": True,
    }
    started = time.perf_counter()
    try:
        response = client.post(ENDPOINT, payload, format="json")
        status_code = response.status_code
    except ConcurrencyConflictError:
        status_code = 409
    except (RedisTimeoutError, RedisError):
        status_code = "exception"
    except Exception:
        status_code = "exception"
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        close_old_connections()
    return {"status": status_code, "elapsed_ms": elapsed_ms}


def run_stress_case(strategy):
    store_services.send_order_confirmation_email.delay = lambda order_id, email: {"mocked": True}
    product, user = reset_case(stock=CONCURRENT_USERS)
    with quiet_expected_benchmark_noise():
        with ThreadPoolExecutor(max_workers=CONCURRENT_USERS, thread_name_prefix="req9-stress") as executor:
            futures = [executor.submit(post_order, user, product.id, index, strategy) for index in range(CONCURRENT_USERS)]
            results = [future.result() for future in as_completed(futures)]

    product.refresh_from_db()
    times = [result["elapsed_ms"] for result in results]
    metrics = summarize_times(times)
    ok = sum(1 for result in results if result["status"] == 201)
    conflicts = sum(1 for result in results if result["status"] == 409)
    errors = sum(1 for result in results if result["status"] not in {201, 409})
    expected_stock = CONCURRENT_USERS - ok
    if strategy == "naive":
        integrity = "❌ FAIL (Race Condition)" if product.stock != expected_stock or Order.objects.count() != ok else "PASS (No Race Observed)"
    else:
        integrity = "✅ PASS (Secure)" if product.stock == expected_stock and Order.objects.count() == ok else "❌ FAIL"
    return {
        "PHASE": "BEFORE" if strategy == "naive" else "AFTER",
        "STRATEGY": strategy,
        "USERS": CONCURRENT_USERS,
        "OK": ok,
        "CONFLICTS": conflicts,
        "ERRORS": errors,
        "AVG MS": f"{metrics['avg_ms']:.1f}",
        "ORDERS": Order.objects.count(),
        "STOCK": product.stock,
        "DATA INTEGRITY": integrity,
    }


def main():
    rows = [
        run_stress_case("naive"),
        run_stress_case("pessimistic"),
    ]
    note = (
        f"Database backend: {connection.vendor}. BEFORE stresses the unsafe baseline with 100 users. "
        "AFTER stresses the locked checkout path. The benchmark succeeds when requests complete without data loss "
        "and stock remains consistent."
    )
    print_ascii_table("Requirement 9 - 100 Concurrent User Stress Testing", rows, note)


if __name__ == "__main__":
    main()
