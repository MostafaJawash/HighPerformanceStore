from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from concurrent.futures import ThreadPoolExecutor, as_completed

from tests_performance.utils import print_dependency_hint, setup_django, timer

try:
    import psutil
    setup_django()
    from store.services import cpu_intensive_invoice, submit_invoice_to_pool
except ModuleNotFoundError as exc:
    print_dependency_hint(exc)
    raise SystemExit(1)


def snapshot():
    process = psutil.Process()
    return process.cpu_percent(interval=0.1), process.memory_info().rss / 1024 / 1024


def run_unbounded(total=100):
    with ThreadPoolExecutor(max_workers=total) as executor:
        futures = [executor.submit(cpu_intensive_invoice, i, 90_000) for i in range(total)]
        return [future.result() for future in as_completed(futures)]


def run_thread_pool(total=100):
    futures = [submit_invoice_to_pool(i) for i in range(total)]
    return [future.result() for future in as_completed(futures)]


if __name__ == "__main__":
    print(f"Before snapshot cpu%,rssMB={snapshot()}")
    with timer("BEFORE unbounded 100 heavy jobs"):
        run_unbounded()
    print(f"After unbounded snapshot cpu%,rssMB={snapshot()}")

    with timer("AFTER fixed ThreadPoolExecutor 100 heavy jobs"):
        run_thread_pool()
    print(f"After pooled snapshot cpu%,rssMB={snapshot()}")

