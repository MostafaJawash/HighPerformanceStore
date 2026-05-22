from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests_performance.benchmark_common import print_ascii_table, quiet_expected_benchmark_noise, summarize_times
from tests_performance.utils import print_dependency_hint, setup_django

try:
    setup_django()
    from store.models import Product
    from store.services import get_product_cached, get_product_naive, get_top_selling_products_cached, invalidate_product_cache
except ModuleNotFoundError as exc:
    print_dependency_hint(exc)
    raise SystemExit(1)


ITERATIONS = 100


def ensure_product():
    product = Product.objects.order_by("id").first()
    if product:
        return product
    return Product.objects.create(name="Distributed Cache Product", price="12.50", stock=500)


def measure(label, func):
    times = []
    errors = 0
    with quiet_expected_benchmark_noise():
        for _ in range(ITERATIONS):
            started = time.perf_counter()
            try:
                func()
            except Exception:
                errors += 1
            times.append((time.perf_counter() - started) * 1000)
    metrics = summarize_times(times)
    return {
        "CASE": label,
        "CALLS": ITERATIONS,
        "ERRORS": errors,
        "AVG MS": f"{metrics['avg_ms']:.2f}",
    }


def main():
    product = ensure_product()
    invalidate_product_cache(product.id)
    get_product_cached(product.id)
    get_top_selling_products_cached(limit=10)

    rows = [
        {"PHASE": "BEFORE", **measure("PostgreSQL direct product read", lambda: get_product_naive(product.id))},
        {"PHASE": "AFTER", **measure("Redis cache-aside product read", lambda: get_product_cached(product.id))},
        {"PHASE": "AFTER", **measure("Redis cache-aside top-selling", lambda: get_top_selling_products_cached(limit=10))},
    ]
    note = (
        "BEFORE reads every hot product request from PostgreSQL. AFTER uses cache-aside: Redis first, "
        "PostgreSQL fallback on miss, then Redis repopulation with TTL. "
        "Redis timeout warnings are muted here because the benchmark treats cache outages as fallback behavior, "
        "not business-logic failures."
    )
    print_ascii_table("Requirement 6 - Distributed Caching Benchmark", rows, note)


if __name__ == "__main__":
    main()
