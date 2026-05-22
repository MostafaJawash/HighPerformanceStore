import functools
import logging
import threading
import time
from collections import deque

logger = logging.getLogger("store.performance")

_metrics_lock = threading.Lock()
_metrics = deque(maxlen=10_000)


def get_performance_metrics():
    with _metrics_lock:
        return list(_metrics)


def log_execution_time(label=None):
    """AOP-style decorator for timing, thread tracing, and error telemetry."""
    def outer(func):
        @functools.wraps(func)
        def inner(*args, **kwargs):
            metric_label = label or func.__qualname__
            thread_id = threading.get_ident()
            native_thread_id = threading.get_native_id()
            start = time.perf_counter()
            success = False
            error_name = None
            try:
                result = func(*args, **kwargs)
                success = True
                return result
            except Exception as exc:
                error_name = type(exc).__name__
                logger.exception("%s failed on thread=%s", metric_label, thread_id)
                raise
            finally:
                elapsed_ms = (time.perf_counter() - start) * 1000
                event = {
                    "label": metric_label,
                    "elapsed_ms": round(elapsed_ms, 3),
                    "thread_id": thread_id,
                    "native_thread_id": native_thread_id,
                    "success": success,
                    "error": error_name,
                    "timestamp": time.time(),
                }
                with _metrics_lock:
                    _metrics.append(event)
                logger.info(
                    "%s took %.2fms thread=%s native_thread=%s success=%s error=%s",
                    metric_label,
                    elapsed_ms,
                    thread_id,
                    native_thread_id,
                    success,
                    error_name,
                )
        return inner
    return outer
