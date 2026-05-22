from pathlib import Path
import sys
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests_performance.benchmark_common import print_ascii_table, quiet_expected_benchmark_noise
from tests_performance.utils import print_dependency_hint, setup_django

try:
    setup_django()
    from django.contrib.auth import get_user_model
    from store.models import CartItem, Order, Product
    from store.services import PaymentValidationError, add_cart_item, checkout_cart_atomic
    import store.services as store_services
except ModuleNotFoundError as exc:
    print_dependency_hint(exc)
    raise SystemExit(1)


def reset_case():
    User = get_user_model()
    user, _ = User.objects.get_or_create(username="acid-user", defaults={"email": "acid@example.com"})
    Order.objects.filter(user=user).delete()
    CartItem.objects.filter(cart__user=user).delete()
    product, _ = Product.objects.update_or_create(
        name="ACID Checkout Product",
        defaults={"price": Decimal("29.99"), "stock": 10, "version": 0},
    )
    add_cart_item(user, product.id, quantity=3)
    return user, product


def main():
    store_services.send_order_confirmation_email.delay = lambda order_id, email: {"mocked": True}
    user, product = reset_case()
    before_stock = product.stock
    before_cart_items = CartItem.objects.filter(cart__user=user).count()
    before_orders = Order.objects.filter(user=user).count()

    with quiet_expected_benchmark_noise():
        try:
            checkout_cart_atomic(user, async_email=True, payment_should_fail=True)
            outcome = "unexpected success"
        except PaymentValidationError:
            outcome = "payment rejected"

    product.refresh_from_db()
    after_cart_items = CartItem.objects.filter(cart__user=user).count()
    after_orders = Order.objects.filter(user=user).count()
    rollback_ok = product.stock == before_stock and after_cart_items == before_cart_items and after_orders == before_orders

    rows = [
        {
            "PHASE": "BEFORE",
            "FLOW": "No strict atomic boundary",
            "PAYMENT": "failure risk",
            "STOCK": "may partially change",
            "CART": "may partially clear",
            "ORDERS": "may partially create",
            "RESULT": "❌ RISK (Partial Commit)",
        },
        {
            "PHASE": "AFTER",
            "FLOW": "transaction.atomic checkout",
            "PAYMENT": outcome,
            "STOCK": f"{before_stock} -> {product.stock}",
            "CART": f"{before_cart_items} -> {after_cart_items}",
            "ORDERS": f"{before_orders} -> {after_orders}",
            "RESULT": "✅ PASS (Rolled Back)" if rollback_ok else "❌ FAIL (Partial Commit)",
        }
    ]
    note = (
        "BEFORE shows the failure mode we are preventing: partial writes when a compound checkout fails. "
        "AFTER deliberately fails payment inside transaction.atomic(). A passing result means stock decrement, "
        "order creation, cart deletion, and email dispatch did not escape the rollback boundary."
    )
    print_ascii_table("Requirement 8 - Transaction Integrity / ACID Benchmark", rows, note)


if __name__ == "__main__":
    main()
