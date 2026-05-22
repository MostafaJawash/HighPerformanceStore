from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from decimal import Decimal

from tests_performance.utils import print_dependency_hint, setup_django, timer

try:
    setup_django()
    from store.models import DailyReport, Order, OrderItem, Product
    from store.services import audit_daily_sales_parallel, audit_sales_naive
except ModuleNotFoundError as exc:
    print_dependency_hint(exc)
    raise SystemExit(1)


def seed(total_items=10_000, product_count=100, items_per_order=10):
    DailyReport.objects.all().delete()
    OrderItem.objects.all().delete()
    Order.objects.all().delete()
    Product.objects.all().delete()

    products = Product.objects.bulk_create(
        [
            Product(
                name=f"Audit Product {i}",
                price=Decimal("10.00") + Decimal(i % 25),
                stock=10_000,
            )
            for i in range(product_count)
        ],
        batch_size=1000,
    )

    order_count = max(1, total_items // items_per_order)
    orders = Order.objects.bulk_create(
        [
            Order(
                customer_email=f"audit-buyer-{i}@example.com",
                status=Order.STATUS_PAID,
                total=Decimal("0"),
            )
            for i in range(order_count)
        ],
        batch_size=1000,
    )

    order_items = []
    for i in range(total_items):
        product = products[i % product_count]
        quantity = (i % 5) + 1
        order_items.append(
            OrderItem(
                order=orders[i % order_count],
                product=product,
                quantity=quantity,
                unit_price=product.price,
            )
        )

    OrderItem.objects.bulk_create(order_items, batch_size=1000)
    print(f"Seeded {total_items} OrderItem sales records across {product_count} products")


if __name__ == "__main__":
    seed()
    with timer("BEFORE naive daily sales audit"):
        print(audit_sales_naive())

    DailyReport.objects.all().delete()
    with timer("AFTER chunked parallel daily sales audit"):
        print(audit_daily_sales_parallel(batch_size=1000))
