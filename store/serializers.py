from rest_framework import serializers
from .models import Order, OrderItem, Product


class ProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = ["id", "name", "price", "stock", "updated_at"]


class OrderItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = OrderItem
        fields = ["id", "product", "product_name", "quantity", "unit_price", "line_total"]


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = ["id", "customer_email", "status", "total", "created_at", "items"]


class PlaceOrderSerializer(serializers.Serializer):
    customer_email = serializers.EmailField()
    product_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1, default=1)
    safe = serializers.BooleanField(default=True)
    async_email = serializers.BooleanField(default=True)


class PriceUpdateSerializer(serializers.Serializer):
    percentage = serializers.DecimalField(max_digits=5, decimal_places=2, default="5.00")
    safe = serializers.BooleanField(default=True)
