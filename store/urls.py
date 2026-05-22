from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .views import CartViewSet, DailyReportViewSet, OrderViewSet, ProductViewSet, ProfileView, RegisterView, daily_sales_audit, generate_invoice

router = DefaultRouter()
router.register("products", ProductViewSet, basename="product")
router.register("orders", OrderViewSet, basename="order")
router.register("cart", CartViewSet, basename="cart")
router.register("daily-reports", DailyReportViewSet, basename="daily-report")

urlpatterns = [
    path("auth/register/", RegisterView.as_view(), name="auth-register"),
    path("auth/login/", TokenObtainPairView.as_view(), name="token-obtain-pair"),
    path("auth/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("auth/profile/", ProfileView.as_view(), name="auth-profile"),
    path("", include(router.urls)),
    path("batch/daily-sales-audit/", daily_sales_audit, name="daily-sales-audit"),
    path("invoices/generate/", generate_invoice, name="generate-invoice"),
]
