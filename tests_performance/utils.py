import os
import time
from contextlib import contextmanager

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")


def setup_django():
    import django
    django.setup()


@contextmanager
def timer(label):
    start = time.perf_counter()
    yield
    elapsed = time.perf_counter() - start
    print(f"{label}: {elapsed:.3f}s")


def print_dependency_hint(exc):
    print(f"Missing dependency: {exc}")
    print("Run: python -m pip install -r requirements.txt")
