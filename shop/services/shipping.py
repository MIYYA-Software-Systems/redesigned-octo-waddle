from django.db import transaction
from django.utils import timezone

from ..models import AuditLog, Job, Order, Shipment
from .checkout import CheckoutError


def record_shipment(*, order, staff, carrier, tracking_number, service=""):
    carrier = (carrier or "").strip()
    tracking_number = (tracking_number or "").strip()
    if not carrier or not tracking_number:
        raise CheckoutError("Enter a carrier and a tracking number.")
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if locked.status not in (Order.Status.PAID, Order.Status.PICKING):
            raise CheckoutError("This order cannot be shipped.")
        shipment = Shipment.objects.create(
            order=locked,
            carrier=carrier,
            service=(service or "").strip(),
            tracking_number=tracking_number,
            shipped_at=timezone.now(),
            status=Shipment.Status.SHIPPED,
        )
        before = {"status": locked.status}
        locked.status = Order.Status.SHIPPED
        locked.save(update_fields=["status"])
        AuditLog.objects.create(
            staff=staff,
            action="record_shipment",
            table_name="shipment",
            row_id=shipment.id,
            before=before,
            after={
                "status": locked.status,
                "carrier": carrier,
                "tracking_number": tracking_number,
                "order_id": locked.id,
            },
        )
        Job.objects.create(
            kind="send_tracking",
            payload={"order_id": locked.id, "shipment_id": shipment.id},
            run_after=timezone.now(),
        )
    return shipment


def mark_picking(*, order, staff):
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if locked.status != Order.Status.PAID:
            raise CheckoutError("Only a paid order can move to picking.")
        before = {"status": locked.status}
        locked.status = Order.Status.PICKING
        locked.save(update_fields=["status"])
        AuditLog.objects.create(
            staff=staff,
            action="mark_picking",
            table_name="order",
            row_id=locked.id,
            before=before,
            after={"status": locked.status},
        )
    return locked
