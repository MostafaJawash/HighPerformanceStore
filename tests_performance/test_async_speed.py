from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from decimal import Decimal

from tests_performance.utils import print_dependency_hint, setup_django, timer

try:
    setup_django()
    from django.conf import settings
    from store.models import Order, Product
    from store.services import place_order_with_locking, place_order_without_locking
except ModuleNotFoundError as exc:
    print_dependency_hint(exc)
    raise SystemExit(1)


def reset_product(stock=10):
    Order.objects.all().delete()
    Product.objects.all().delete()
    return Product.objects.create(name="Async Email Demo", price=Decimal("12.50"), stock=stock)


if __name__ == "__main__":
    if settings.CELERY_TASK_ALWAYS_EAGER:
        print("Celery mode: eager/local fallback. Tasks execute inline, so no async speedup is expected.")
    else:
        print(f"Celery mode: broker={settings.CELERY_BROKER_URL}, backend={settings.CELERY_RESULT_BACKEND}")

    product = reset_product()
    with timer("BEFORE sync email in request"):
        place_order_without_locking("sync@example.com", product.id, quantity=1, send_email_sync=True)

    product = reset_product()
    with timer("AFTER Celery queued email"):
        try:
            place_order_with_locking("async@example.com", product.id, quantity=1, async_email=True)
        except Exception as exc:
            print("Celery/Redis is not running, so the enqueue step failed.")
            print("Start Redis and a worker, or set CELERY_TASK_ALWAYS_EAGER=True for local smoke tests.")
            print(f"Error: {exc}")



