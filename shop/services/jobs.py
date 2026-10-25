from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from ..human import dollars
from ..models import Job, Order, Shipment

CUSTOMER_VISIBLE = {Order.Status.PAID, Order.Status.PICKING, Order.Status.SHIPPED}


def run_due_jobs():
    now = timezone.now()
    finished = 0
    due = Job.objects.filter(done_at__isnull=True, run_after__lte=now).order_by("id")
    for job in due:
        try:
            handled = _run(job)
        except Exception:
            job.attempts += 1
            job.last_error = "The job failed."
            job.run_after = timezone.now() + timedelta(minutes=5)
            job.save(update_fields=["attempts", "last_error", "run_after"])
            continue
        if handled:
            finished += 1
    return finished


def _run(job):
    if job.kind == "send_order_confirmation":
        return _send_confirmation(job)
    if job.kind == "send_tracking":
        return _send_tracking(job)
    if job.kind == "email_staff_amount_mismatch":
        return _send_staff_alert(job)
    job.last_error = "Unknown job."
    job.done_at = timezone.now()
    job.save(update_fields=["last_error", "done_at"])
    return True


def _send_confirmation(job):
    order = Order.objects.get(pk=job.payload["order_id"])
    if order.status not in CUSTOMER_VISIBLE:
        job.run_after = timezone.now() + timedelta(minutes=2)
        job.save(update_fields=["run_after"])
        return False
    token = job.payload.get("token") or ""
    link = _order_link(order, token)
    send_mail(
        subject=f"Order {order.public_number} is paid",
        message=(
            f"Your Quality Diesel Parts order {order.public_number} is paid.\n"
            f"Total: {dollars(order.total_cents)} USD.\n"
            f"View the order:\n{link}\n"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[order.email],
    )
    payload = dict(job.payload)
    payload["token"] = ""
    job.payload = payload
    job.done_at = timezone.now()
    job.save(update_fields=["payload", "done_at"])
    return True


def _send_tracking(job):
    order = Order.objects.get(pk=job.payload["order_id"])
    shipment = Shipment.objects.get(pk=job.payload["shipment_id"])
    send_mail(
        subject=f"Order {order.public_number} has a tracking number",
        message=(
            f"A shipment was recorded for order {order.public_number}.\n"
            f"Carrier: {shipment.carrier}\n"
            f"Tracking number: {shipment.tracking_number}\n"
            "Open the order link from your payment email to see it.\n"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[order.email],
    )
    job.done_at = timezone.now()
    job.save(update_fields=["done_at"])
    return True


def _send_staff_alert(job):
    if not settings.SHOP_STAFF_EMAIL:
        job.last_error = "No SHOP_STAFF_EMAIL is set, so the alert was not sent."
        job.done_at = timezone.now()
        job.save(update_fields=["last_error", "done_at"])
        return True
    order = Order.objects.get(pk=job.payload["order_id"])
    send_mail(
        subject=f"Review payment for {order.public_number}",
        message=(
            f"Order {order.public_number} needs a person to look at the payment. Do not ship it.\n"
            f"Order total cents: {order.total_cents}. Paid cents: {job.payload.get('paid_cents')}.\n"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[settings.SHOP_STAFF_EMAIL],
    )
    job.done_at = timezone.now()
    job.save(update_fields=["done_at"])
    return True


def _order_link(order, token):
    if not token:
        return "(the link was already sent)"
    return f"{settings.SHOP_BASE_URL}/orders/{order.public_number}/{token}/"
