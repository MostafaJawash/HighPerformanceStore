import logging
import statistics
import sys
from contextlib import contextmanager

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

QUIET_LOGGERS = ("store.performance", "store.services", "django.request")


@contextmanager
def quiet_expected_benchmark_noise():
    previous = {}
    for logger_name in QUIET_LOGGERS:
        logger = logging.getLogger(logger_name)
        previous[logger_name] = (logger.level, logger.disabled, logger.propagate)
        logger.setLevel(logging.CRITICAL)
        logger.disabled = True
        logger.propagate = False
    try:
        yield
    finally:
        for logger_name, (level, disabled, propagate) in previous.items():
            logger = logging.getLogger(logger_name)
            logger.setLevel(level)
            logger.disabled = disabled
            logger.propagate = propagate


def percentile(values, rank):
    if not values:
        return 0
    values = sorted(values)
    index = min(len(values) - 1, int(round((rank / 100) * (len(values) - 1))))
    return values[index]


def summarize_times(values):
    return {
        "avg_ms": statistics.mean(values) if values else 0,
    }


def print_ascii_table(title, rows, note=None):
    if not rows:
        print(f"\n{title}\nNo rows to display.")
        return

    headers = list(rows[0].keys())
    widths = {
        header: max(len(str(header)), *(len(str(row[header])) for row in rows))
        for header in headers
    }
    border = "+" + "+".join("-" * (widths[header] + 2) for header in headers) + "+"

    print(f"\n{title}")
    print(border)
    print("| " + " | ".join(f"{header:<{widths[header]}}" for header in headers) + " |")
    print(border)
    for row in rows:
        print("| " + " | ".join(f"{str(row[header]):<{widths[header]}}" for header in headers) + " |")
    print(border)
