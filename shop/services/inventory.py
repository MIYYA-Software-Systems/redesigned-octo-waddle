from django.db import transaction
from django.utils import timezone

from ..models import InventoryBalance, InventoryMovement, InventoryReservation, Location


def main_location():
    location = Location.objects.filter(name="main").first()
    if location is None:
        raise LookupError("The stock location main is not set up yet.")
    return location


def release_reservation(reservation):
    """Return a hold to available stock. Caller must be inside a transaction."""
    if reservation.status != InventoryReservation.Status.ACTIVE:
        return False
    balance = InventoryBalance.objects.select_for_update().get(
        product=reservation.product,
        location=main_location(),
    )
    balance.qty_reserved -= reservation.qty
    balance.save(update_fields=["qty_on_hand", "qty_reserved"])
    InventoryMovement.objects.create(
        product=reservation.product,
        qty_delta=0,
        reason=InventoryMovement.Reason.RELEASE,
        order=reservation.order,
        note=f"released {reservation.qty}",
    )
    reservation.status = InventoryReservation.Status.RELEASED
    reservation.save(update_fields=["status"])
    return True


def release_order_holds(order):
    released = 0
    reservations = InventoryReservation.objects.select_for_update().filter(
        order=order,
        status=InventoryReservation.Status.ACTIVE,
    )
    for reservation in reservations:
        if release_reservation(reservation):
            released += 1
    return released


def release_expired_holds():
    now = timezone.now()
    ids = list(
        InventoryReservation.objects.filter(
            status=InventoryReservation.Status.ACTIVE,
            expires_at__lt=now,
        ).values_list("id", flat=True)
    )
    released = 0
    for reservation_id in ids:
        with transaction.atomic():
            reservation = (
                InventoryReservation.objects.select_for_update()
                .filter(pk=reservation_id, status=InventoryReservation.Status.ACTIVE)
                .first()
            )
            if reservation is None or reservation.expires_at >= timezone.now():
                continue
            if release_reservation(reservation):
                released += 1
    return released


def commit_order_holds(order):
    """Turn active holds into a real deduction. Caller must be inside a transaction."""
    reservations = list(
        InventoryReservation.objects.select_for_update().filter(
            order=order,
            status=InventoryReservation.Status.ACTIVE,
        )
    )
    if not reservations:
        raise RuntimeError("No active hold to commit.")
    location = main_location()
    for reservation in reservations:
        balance = InventoryBalance.objects.select_for_update().get(
            product=reservation.product,
            location=location,
        )
        if balance.qty_reserved < reservation.qty or balance.qty_on_hand < reservation.qty:
            raise RuntimeError("Stock hold could not be committed.")
        balance.qty_on_hand -= reservation.qty
        balance.qty_reserved -= reservation.qty
        balance.save(update_fields=["qty_on_hand", "qty_reserved"])
        InventoryMovement.objects.create(
            product=reservation.product,
            qty_delta=-reservation.qty,
            reason=InventoryMovement.Reason.COMMIT,
            order=order,
            note=f"committed {reservation.qty}",
        )
        reservation.status = InventoryReservation.Status.COMMITTED
        reservation.save(update_fields=["status"])
    return len(reservations)
