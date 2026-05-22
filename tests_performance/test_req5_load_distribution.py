from pathlib import Path
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests_performance.benchmark_common import print_ascii_table, quiet_expected_benchmark_noise, summarize_times
from tests_performance.utils import print_dependency_hint, setup_django

try:
    setup_django()
    from django.db import close_old_connections
    from rest_framework.test import APIClient
    from store.models import Product
except ModuleNotFoundError as exc:
    print_dependency_hint(exc)
    raise SystemExit(1)


CONCURRENT_REQUESTS = 100
SIMULATED_SERVERS = ("api-node-1", "api-node-2", "api-node-3", "api-node-4")


def ensure_product():
    product = Product.objects.order_by("id").first()
    if product:
        return product
    return Product.objects.create(name="Load Distribution Product", price="9.99", stock=500)


def hit_catalog(product_id, index, distributed=True):
    close_old_connections()
    server = SIMULATED_SERVERS[index % len(SIMULATED_SERVERS)] if distributed else SIMULATED_SERVERS[0]
    client = APIClient()
    started = time.perf_counter()
    try:
        response = client.get(f"/api/products/{product_id}/", HTTP_X_SIMULATED_SERVER=server)
        status_code = response.status_code
    except Exception:
        status_code = "exception"
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        close_old_connections()
    return {"server": server, "status": status_code, "elapsed_ms": elapsed_ms}


def main():
    product = ensure_product()
    with quiet_expected_benchmark_noise():
        with ThreadPoolExecutor(max_workers=CONCURRENT_REQUESTS, thread_name_prefix="req5-load") as executor:
            before_futures = [
                executor.submit(hit_catalog, product.id, index, False)
                for index in range(CONCURRENT_REQUESTS)
            ]
            before_results = [future.result() for future in as_completed(before_futures)]
            after_futures = [
                executor.submit(hit_catalog, product.id, index, True)
                for index in range(CONCURRENT_REQUESTS)
            ]
            after_results = [future.result() for future in as_completed(after_futures)]

    rows = []
    before_times = [result["elapsed_ms"] for result in before_results]
    before_ok = sum(1 for result in before_results if result["status"] == 200)
    before_metrics = summarize_times(before_times)
    rows.append(
        {
            "PHASE": "BEFORE",
            "SERVER": "single-api-node",
            "REQUESTS": len(before_results),
            "OK": before_ok,
            "ERRORS": len(before_results) - before_ok,
            "AVG MS": f"{before_metrics['avg_ms']:.1f}",
        }
    )
    for server in SIMULATED_SERVERS:
        server_results = [result for result in after_results if result["server"] == server]
        times = [result["elapsed_ms"] for result in server_results]
        ok_count = sum(1 for result in server_results if result["status"] == 200)
        metrics = summarize_times(times)
        rows.append(
            {
                "PHASE": "AFTER",
                "SERVER": server,
                "REQUESTS": len(server_results),
                "OK": ok_count,
                "ERRORS": len(server_results) - ok_count,
                "AVG MS": f"{metrics['avg_ms']:.1f}",
            }
        )

    expected_per_node = CONCURRENT_REQUESTS / len(SIMULATED_SERVERS)
    after_rows = [row for row in rows if row["PHASE"] == "AFTER"]
    max_skew = max(abs(row["REQUESTS"] - expected_per_node) for row in after_rows)
    note = (
        "BEFORE sends all traffic to one API node. "
        f"AFTER simulates round-robin load distribution across {len(SIMULATED_SERVERS)} API nodes. "
        f"The maximum request-count skew is {max_skew:.1f}, showing whether traffic is evenly spread before "
        "database or cache performance is analyzed."
    )
    print_ascii_table("Requirement 5 - Load Distribution Benchmark", rows, note)


if __name__ == "__main__":
    main()
