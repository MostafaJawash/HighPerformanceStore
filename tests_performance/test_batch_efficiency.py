from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from decimal import Decimal

from tests_performance.utils import print_dependency_hint, setup_django, timer

try:
    setup_django()
    from store.models import Order, Product
    from store.services import update_prices_naive, update_prices_parallel_bulk
except ModuleNotFoundError as exc:
    print_dependency_hint(exc)
    raise SystemExit(1)


def seed(total=10_000):
    Order.objects.all().delete()
    Product.objects.all().delete()
    Product.objects.bulk_create(
        [Product(name=f"Batch Product {i}", price=Decimal("20.00"), stock=50) for i in range(total)],
        batch_size=1000,
    )
    print(f"Seeded {total} products")


if __name__ == "__main__":
    seed()
    with timer("BEFORE naive save loop"):
        print(f"Updated {update_prices_naive(5)} products")

    seed()
    with timer("AFTER chunked parallel bulk_update"):
        print(f"Updated {update_prices_parallel_bulk(5, batch_size=1000)} products")



