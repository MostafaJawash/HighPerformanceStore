from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from .models import Order, Product
from .serializers import OrderSerializer, PlaceOrderSerializer, PriceUpdateSerializer, ProductSerializer
from .services import (
    OutOfStockError,
    generate_invoice_unbounded,
    place_order_with_locking,
    place_order_without_locking,
    submit_invoice_to_pool,
    update_prices_naive,
    update_prices_parallel_bulk,
)


class ProductViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Product.objects.all().order_by("id")
    serializer_class = ProductSerializer


class OrderViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Order.objects.prefetch_related("items__product").all().order_by("-created_at")
    serializer_class = OrderSerializer

    @action(detail=False, methods=["post"], url_path="place")
    def place(self, request):
        serializer = PlaceOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            if data["safe"]:
                order = place_order_with_locking(
                    customer_email=data["customer_email"],
                    product_id=data["product_id"],
                    quantity=data["quantity"],
                    async_email=data["async_email"],
                )
            else:
                order = place_order_without_locking(
                    customer_email=data["customer_email"],
                    product_id=data["product_id"],
                    quantity=data["quantity"],
                    send_email_sync=not data["async_email"],
                )
        except OutOfStockError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


@api_view(["POST"])
def batch_price_update(request):
    serializer = PriceUpdateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    percentage = serializer.validated_data["percentage"]
    safe = serializer.validated_data["safe"]
    count = update_prices_parallel_bulk(percentage) if safe else update_prices_naive(percentage)
    return Response({"updated": count, "mode": "parallel_bulk" if safe else "naive_loop"})


@api_view(["POST"])
def generate_invoice(request):
    order_id = int(request.data.get("order_id", 1))
    pooled = bool(request.data.get("pooled", True))
    if pooled:
        future = submit_invoice_to_pool(order_id)
        return Response({"accepted": True, "mode": "thread_pool", "done": future.done()})
    result = generate_invoice_unbounded(order_id)
    return Response({"accepted": True, "mode": "unbounded", "result": result})
