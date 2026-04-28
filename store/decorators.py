import functools
import logging
import time

logger = logging.getLogger("store.performance")


def log_execution_time(label=None):
    """AOP-style decorator for cross-cutting performance timing."""
    def outer(func):
        @functools.wraps(func)
        def inner(*args, **kwargs):
            start = time.perf_counter()
            try:
                return func(*args, **kwargs)
            finally:
                elapsed_ms = (time.perf_counter() - start) * 1000
                logger.info("%s took %.2fms", label or func.__qualname__, elapsed_ms)
        return inner
    return outer
