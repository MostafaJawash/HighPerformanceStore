from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import OrderViewSet, ProductViewSet, batch_price_update, generate_invoice

router = DefaultRouter()
router.register("products", ProductViewSet, basename="product")
router.register("orders", OrderViewSet, basename="order")

urlpatterns = [
    path("", include(router.urls)),
    path("batch/price-update/", batch_price_update, name="batch-price-update"),
    path("invoices/generate/", generate_invoice, name="generate-invoice"),
]
