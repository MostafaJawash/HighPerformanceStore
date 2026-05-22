from rest_framework import generics, permissions, status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from .models import CartItem, DailyReport, Order, Product
from .serializers import (
    CartItemMutationSerializer,
    CartSerializer,
    DailyReportSerializer,
    OrderSerializer,
    PlaceOrderSerializer,
    ProductSerializer,
    RegisterSerializer,
    UserProfileSerializer,
)
from .services import (
    ConcurrencyConflictError,
    EmptyCartError,
    InvalidOrderStateError,
    OutOfStockError,
    PaymentValidationError,
    add_cart_item,
    checkout_cart_atomic,
    generate_invoice_unbounded,
    get_product_cached,
    get_top_selling_products_cached,
    invalidate_product_cache,
    get_or_create_cart,
    pay_order,
    place_order_optimistic,
    place_order_with_locking,
    place_order_without_locking,
    remove_cart_item,
    submit_invoice_to_pool,
    update_cart_item,
    audit_daily_sales_parallel,
)


class IsAdminOrReadOnly(permissions.BasePermission):
    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        return bool(request.user and request.user.is_staff)


class RegisterView(generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]


class ProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = UserProfileSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return self.request.user


class ProductViewSet(viewsets.ModelViewSet):
    queryset = Product.objects.all().order_by("id")
    serializer_class = ProductSerializer
    permission_classes = [IsAdminOrReadOnly]

    def get_queryset(self):
        queryset = super().get_queryset()
        search = self.request.query_params.get("search")
        min_price = self.request.query_params.get("min_price")
        max_price = self.request.query_params.get("max_price")
        in_stock = self.request.query_params.get("in_stock")
        ordering = self.request.query_params.get("ordering")

        if search:
            queryset = queryset.filter(name__icontains=search)
        if min_price:
            queryset = queryset.filter(price__gte=min_price)
        if max_price:
            queryset = queryset.filter(price__lte=max_price)
        if in_stock is not None:
            queryset = queryset.filter(stock__gt=0) if in_stock.lower() in {"1", "true", "yes"} else queryset.filter(stock=0)
        if ordering in {"id", "-id", "name", "-name", "price", "-price", "updated_at", "-updated_at"}:
            queryset = queryset.order_by(ordering)
        return queryset

    def retrieve(self, request, *args, **kwargs):
        try:
            return Response(get_product_cached(kwargs["pk"]))
        except Product.DoesNotExist:
            return Response({"detail": "Product not found"}, status=status.HTTP_404_NOT_FOUND)

    def perform_create(self, serializer):
        product = serializer.save()
        invalidate_product_cache(product.id)

    def perform_update(self, serializer):
        product = serializer.save()
        invalidate_product_cache(product.id)

    def perform_destroy(self, instance):
        product_id = instance.id
        super().perform_destroy(instance)
        invalidate_product_cache(product_id)

    @action(detail=False, methods=["get"], url_path="top-selling")
    def top_selling(self, request):
        limit = min(int(request.query_params.get("limit", 10)), 100)
        return Response(get_top_selling_products_cached(limit=limit))


class DailyReportViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = DailyReport.objects.select_related("product").all()
    serializer_class = DailyReportSerializer
    permission_classes = [permissions.IsAdminUser]


class OrderViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Order.objects.select_related("user").prefetch_related("items__product").all().order_by("-created_at")
    serializer_class = OrderSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.request.user.is_staff:
            return queryset
        return queryset.filter(user=self.request.user)

    @action(detail=False, methods=["post"], url_path="place")
    def place(self, request):
        serializer = PlaceOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        strategy = data.get("concurrency_strategy")
        if not strategy:
            strategy = "pessimistic" if data["safe"] else "naive"
        try:
            if strategy == "pessimistic":
                order = place_order_with_locking(
                    customer_email=data["customer_email"],
                    product_id=data["product_id"],
                    quantity=data["quantity"],
                    async_email=data["async_email"],
                    user=request.user,
                )
            elif strategy == "optimistic":
                order = place_order_optimistic(
                    customer_email=data["customer_email"],
                    product_id=data["product_id"],
                    quantity=data["quantity"],
                    async_email=data["async_email"],
                    user=request.user,
                )
            else:
                order = place_order_without_locking(
                    customer_email=data["customer_email"],
                    product_id=data["product_id"],
                    quantity=data["quantity"],
                    send_email_sync=not data["async_email"],
                    user=request.user,
                )
        except Product.DoesNotExist:
            return Response({"detail": "Product not found"}, status=status.HTTP_404_NOT_FOUND)
        except OutOfStockError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ConcurrencyConflictError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"], url_path="checkout")
    def checkout(self, request):
        try:
            order = checkout_cart_atomic(
                request.user,
                async_email=bool(request.data.get("async_email", True)),
                payment_should_fail=bool(request.data.get("payment_should_fail", False)),
            )
        except EmptyCartError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except OutOfStockError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except PaymentValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_402_PAYMENT_REQUIRED)
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="pay")
    def pay(self, request, pk=None):
        order = self.get_object()
        try:
            order = pay_order(order)
        except InvalidOrderStateError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"detail": "Payment accepted", "order": OrderSerializer(order).data})


class CartViewSet(viewsets.ViewSet):
    permission_classes = [permissions.IsAuthenticated]

    def list(self, request):
        cart = get_or_create_cart(request.user)
        return Response(CartSerializer(cart).data)

    @action(detail=False, methods=["post", "patch", "delete"], url_path="items")
    def items(self, request):
        serializer = CartItemMutationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product_id = serializer.validated_data["product_id"]
        quantity = serializer.validated_data["quantity"]

        try:
            if request.method == "POST":
                item = add_cart_item(request.user, product_id, quantity)
                return Response({"item": item.id, "detail": "Item added to cart"}, status=status.HTTP_201_CREATED)
            if request.method == "PATCH":
                item = update_cart_item(request.user, product_id, quantity)
                return Response({"item": item.id, "detail": "Item quantity updated"})
            removed = remove_cart_item(request.user, product_id)
        except Product.DoesNotExist:
            return Response({"detail": "Product not found"}, status=status.HTTP_404_NOT_FOUND)
        except CartItem.DoesNotExist:
            return Response({"detail": "Item not found in cart"}, status=status.HTTP_404_NOT_FOUND)
        except OutOfStockError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if not removed:
            return Response({"detail": "Item not found in cart"}, status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
def daily_sales_audit(request):
    batch_size = int(request.data.get("batch_size", 1000))
    result = audit_daily_sales_parallel(batch_size=batch_size)
    return Response({"mode": "parallel_daily_sales_audit", **result})


@api_view(["POST"])
def generate_invoice(request):
    order_id = int(request.data.get("order_id", 1))
    pooled = bool(request.data.get("pooled", True))
    if pooled:
        future = submit_invoice_to_pool(order_id)
        return Response({"accepted": True, "mode": "thread_pool", "done": future.done()})
    result = generate_invoice_unbounded(order_id)
    return Response({"accepted": True, "mode": "unbounded", "result": result})
