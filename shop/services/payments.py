import logging

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from ..models import Job, Order, Payment, WebhookEvent
from .inventory import commit_order_holds

logger = logging.getLogger(__name__)

FULFILLED = {
    Order.Status.PAID,
    Order.Status.PICKING,
    Order.Status.SHIPPED,
    Order.Status.REFUNDED,
}


class InvalidSignature(Exception):
    pass


class WebhookProcessingError(Exception):
    pass


def apply_webhook(payload, signature):
    event = _verified_event(payload, signature)
    event_id = str(event["id"])
    event_type = str(event["type"])
    try:
        with transaction.atomic():
            WebhookEvent.objects.create(
                provider="stripe",
                event_id=event_id,
                result="processed",
            )
            if event_type == "checkout.session.completed":
                _complete_checkout(event)
            elif event_type == "checkout.session.expired":
                _expire_checkout(event)
                WebhookEvent.objects.filter(provider="stripe", event_id=event_id).update(
                    result="ignored",
                    processed_at=timezone.now(),
                )
            else:
                WebhookEvent.objects.filter(provider="stripe", event_id=event_id).update(
                    result="ignored",
                    processed_at=timezone.now(),
                )
    except IntegrityError:
        if WebhookEvent.objects.filter(provider="stripe", event_id=event_id).exists():
            return "duplicate"
        logger.error("Webhook %s hit a database constraint", event_id)
        raise WebhookProcessingError()
    except InvalidSignature:
        raise
    except Exception:
        logger.error("Webhook %s was not saved", event_id)
        raise WebhookProcessingError()
    return "ok"


def _verified_event(payload, signature):
    secret = settings.STRIPE_WEBHOOK_SECRET
    if not secret or not signature:
        raise InvalidSignature()
    try:
        import stripe

        return stripe.Webhook.construct_event(payload, signature, secret)
    except Exception as exc:
        raise InvalidSignature() from exc


def _complete_checkout(event):
    session = event["data"]["object"]
    order = _lock_order(session)
    event_id = str(event["id"])
    if order.status in FULFILLED:
        _mark(event_id, "processed")
        return
    if order.status == Order.Status.PAID_NEEDS_REVIEW:
        _mark(event_id, "processed")
        return

    amount = session.get("amount_total")
    currency = (session.get("currency") or "").lower()
    payment_intent = session.get("payment_intent") or ""
    session_id = session.get("id") or ""
    amounts_match = currency == "usd" and amount == order.total_cents
    session_matches = (
        not order.stripe_checkout_session_id or order.stripe_checkout_session_id == session_id
    )
    active = list(order.reservations.select_for_update().filter(status="active"))

    if not amounts_match or not session_matches or order.status != Order.Status.PENDING_PAYMENT or not active:
        _mark_needs_review(order, event_id, amount, payment_intent, session_id)
        return

    if session_id and not order.stripe_checkout_session_id:
        order.stripe_checkout_session_id = session_id
    if payment_intent:
        order.stripe_payment_intent_id = payment_intent
    order.status = Order.Status.PAID
    order.paid_at = timezone.now()
    order.save(
        update_fields=[
            "status",
            "paid_at",
            "stripe_checkout_session_id",
            "stripe_payment_intent_id",
        ]
    )
    commit_order_holds(order)
    Payment.objects.create(
        order=order,
        provider="stripe",
        provider_event_id=event_id,
        amount_cents=amount,
        currency="USD",
        status=Payment.Status.PAID,
    )
    _mark(event_id, "processed")
    logger.info("Order %s marked paid", order.id)


def _mark_needs_review(order, event_id, amount, payment_intent, session_id):
    if session_id and not order.stripe_checkout_session_id:
        order.stripe_checkout_session_id = session_id
    if payment_intent and not order.stripe_payment_intent_id:
        order.stripe_payment_intent_id = payment_intent
    order.status = Order.Status.PAID_NEEDS_REVIEW
    order.save(
        update_fields=["status", "stripe_checkout_session_id", "stripe_payment_intent_id"]
    )
    paid_cents = amount if isinstance(amount, int) else None
    if paid_cents is not None and not Payment.objects.filter(provider_event_id=event_id).exists():
        Payment.objects.create(
            order=order,
            provider="stripe",
            provider_event_id=event_id,
            amount_cents=paid_cents,
            currency="USD",
            status=Payment.Status.NEEDS_REVIEW,
        )
    if not Job.objects.filter(kind="email_staff_amount_mismatch", payload__order_id=order.id).exists():
        Job.objects.create(
            kind="email_staff_amount_mismatch",
            payload={"order_id": order.id, "paid_cents": paid_cents},
            run_after=timezone.now(),
        )
    _mark(event_id, "needs_review")
    logger.info("Order %s needs review after webhook %s", order.id, event_id)


def _expire_checkout(event):
    session = event["data"]["object"]
    order = _find_order(session)
    if order is None or order.status != Order.Status.PENDING_PAYMENT:
        return
    from .inventory import release_order_holds

    locked = Order.objects.select_for_update().get(pk=order.pk)
    if locked.status != Order.Status.PENDING_PAYMENT:
        return
    release_order_holds(locked)


def _lock_order(session):
    order = _find_order(session)
    if order is None:
        raise WebhookProcessingError()
    return Order.objects.select_for_update().get(pk=order.pk)


def _find_order(session):
    metadata = session.get("metadata") or {}
    raw_id = session.get("client_reference_id") or metadata.get("order_id")
    if raw_id is None:
        return None
    try:
        return Order.objects.get(pk=int(raw_id))
    except (Order.DoesNotExist, TypeError, ValueError):
        return None


def _mark(event_id, result):
    WebhookEvent.objects.filter(provider="stripe", event_id=event_id).update(
        result=result,
        processed_at=timezone.now(),
    )
