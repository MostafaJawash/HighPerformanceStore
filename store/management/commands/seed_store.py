from decimal import Decimal
from django.core.management.base import BaseCommand
from store.models import Order, Product


class Command(BaseCommand):
    help = "Seed products for API demos and performance benchmarks."

    def add_arguments(self, parser):
        parser.add_argument("--products", type=int, default=1000)
        parser.add_argument("--stock", type=int, default=100)

    def handle(self, *args, **options):
        total = options["products"]
        stock = options["stock"]
        Order.objects.all().delete()
        Product.objects.all().delete()
        products = [
            Product(name=f"Performance Product {i}", price=Decimal("10.00") + i % 100, stock=stock)
            for i in range(1, total + 1)
        ]
        Product.objects.bulk_create(products, batch_size=1000)
        self.stdout.write(self.style.SUCCESS(f"Seeded {total} products with stock={stock}."))


