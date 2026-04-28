import time
from celery import shared_task
from django.core.mail import send_mail
from django.conf import settings


@shared_task(name="store.send_order_confirmation_email")
def send_order_confirmation_email(order_id, customer_email):
    # Simulates a real third-party SMTP/API delay for the university benchmark.
    time.sleep(3)
    send_mail(
        subject=f"Order #{order_id} confirmed",
        message="Thank you for your purchase. Your order is being processed.",
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[customer_email],
        fail_silently=False,
    )
    return {"order_id": order_id, "email": customer_email}
