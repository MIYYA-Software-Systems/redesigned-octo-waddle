import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from ..human import dollars
from ..models import (
    Customer,
    InventoryBalance,
    InventoryMovement,
    InventoryReservation,
    Job,
    Order,
    OrderLine,
    ShopSetting,
)
from .access import hash_token
from .catalog import NotForSale, open_price_cents, require_sellable
from .inventory import main_location, release_order_holds

logger = logging.getLogger(__name__)

NOT_CONFIGURED = (
    "Card checkout is not configured. Your order is saved and the parts are held for 30 minutes. "
    "Nothing was charged."
)
STRIPE_FAILED = (
    "Your order is saved. Stripe did not start a checkout, so nothing was charged. "
    "The parts stay held for 30 minutes."
)
LIVE_KEY_REFUSED = (
    "A live Stripe key is set. This shop stays in test mode and did not start a live charge. "
    "Your order is saved and nothing was charged."
)


class CheckoutError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


class JustSold(CheckoutError):
    def __init__(self, product_name):
        super().__init__(f"{product_name} was just sold. Your order was not placed.")
        self.product_name = product_name


class ShipTo:
    def __init__(self, email, name, phone, line1, line2, city, region, postal_code):
        self.email = email
        self.name = name
        self.phone = phone or ""
        self.line1 = line1
        self.line2 = line2 or ""
        self.city = city
        self.region = region
        self.postal_code = postal_code


class CheckoutResult:
    def __init__(self, order, created, token, payment_url, configuration_message):
        self.order = order
        self.created = created
        self.token = token
        self.payment_url = payment_url
        self.configuration_message = configuration_message


def start_checkout(*, idempotency_key, ship_to, lines, remembered_payment_url=None):
    if not _valid_key(idempotency_key):
        raise CheckoutError("Open the checkout page again.")

    existing = Order.objects.filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        order, created, token = existing, False, None
    elif not lines:
        raise CheckoutError("Your cart is empty.")
    else:
        try:
            order, created, token = _save_order(idempotency_key, ship_to, lines)
        except IntegrityError:
            order = Order.objects.filter(idempotency_key=idempotency_key).first()
            if order is None:
                raise CheckoutError("The order could not be placed. Nothing was charged.")
            created = False
            token = None

    if order.stripe_checkout_session_id:
        url = remembered_payment_url
        message = None
        if not url and _stripe_ready():
            url = _retrieve_payment_url(order)
        return CheckoutResult(order, created, token, url, message)

    if token is None:
        token = _token_from_job(order)
    url, message = _start_stripe(order, token)
    return CheckoutResult(order, created, token, url, message)


def cancel_pending_order(order):
    if order.status != Order.Status.PENDING_PAYMENT:
        raise CheckoutError("This order cannot be cancelled.")
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if locked.status != Order.Status.PENDING_PAYMENT:
            raise CheckoutError("This order cannot be cancelled.")
        release_order_holds(locked)
        locked.status = Order.Status.CANCELLED
        locked.cancelled_at = timezone.now()
        locked.save(update_fields=["status", "cancelled_at"])
    order.refresh_from_db()
    return order


def _save_order(idempotency_key, ship_to, lines):
    with transaction.atomic():
        existing = Order.objects.filter(idempotency_key=idempotency_key).first()
        if existing is not None:
            return existing, False, None

        prepared = _prepare_lines(lines)
        location = main_location()
        product_ids = sorted(item["product"].id for item in prepared)
        balances = {
            balance.product_id: balance
            for balance in InventoryBalance.objects.select_for_update()
            .filter(location=location, product_id__in=product_ids)
            .order_by("product_id")
        }
        for item in prepared:
            balance = balances.get(item["product"].id)
            available = 0 if balance is None else balance.qty_on_hand - balance.qty_reserved
            if available < item["qty"]:
                raise JustSold(item["product"].name)

        ShopSetting.objects.get_or_create(pk=1)
        shop = ShopSetting.objects.select_for_update().get(pk=1)
        subtotal = sum(item["unit_cents"] * item["qty"] for item in prepared)
        shipping = shop.shipping_cents
        tax = shop.tax_cents
        total = subtotal + shipping + tax
        shop.next_order_number += 1
        public_number = f"QDP-{shop.next_order_number}"
        shop.save(update_fields=["next_order_number"])

        token = secrets.token_urlsafe(32)
        customer = Customer.objects.create(
            email=ship_to.email,
            name=ship_to.name,
            phone=ship_to.phone,
        )
        order = Order.objects.create(
            public_number=public_number,
            idempotency_key=idempotency_key,
            access_token_hash=hash_token(token),
            status=Order.Status.PENDING_PAYMENT,
            currency="USD",
            subtotal_cents=subtotal,
            shipping_cents=shipping,
            tax_cents=tax,
            total_cents=total,
            email=ship_to.email,
            customer=customer,
            ship_name=ship_to.name,
            ship_line1=ship_to.line1,
            ship_line2=ship_to.line2,
            ship_city=ship_to.city,
            ship_region=ship_to.region,
            ship_postal_code=ship_to.postal_code,
            ship_country="US",
        )
        for item in prepared:
            product = item["product"]
            OrderLine.objects.create(
                order=order,
                product=product,
                shown_reference_filter=item["record"],
                sku_snapshot=product.sku,
                name_snapshot=product.name,
                unit_price_cents=item["unit_cents"],
                qty=item["qty"],
                line_total_cents=item["unit_cents"] * item["qty"],
            )
            balance = balances[product.id]
            balance.qty_reserved += item["qty"]
            balance.save(update_fields=["qty_on_hand", "qty_reserved"])
            InventoryReservation.objects.create(
                product=product,
                order=order,
                qty=item["qty"],
                status=InventoryReservation.Status.ACTIVE,
                expires_at=timezone.now() + timedelta(minutes=settings.HOLD_MINUTES),
            )
            InventoryMovement.objects.create(
                product=product,
                qty_delta=0,
                reason=InventoryMovement.Reason.RESERVE,
                order=order,
                note=f"reserved {item['qty']}",
            )
        # The email worker needs the raw token once. It is cleared after the message is sent.
        # The order row keeps only the hash. Guessing the public number does not open the order.
        Job.objects.create(
            kind="send_order_confirmation",
            payload={"order_id": order.id, "token": token},
            run_after=timezone.now(),
        )
        return order, True, token


def _prepare_lines(lines):
    prepared = []
    seen = set()
    for line in lines:
        qty = int(line["qty"])
        if qty < 1 or qty > 99:
            raise CheckoutError("Enter a quantity from 1 to 99.")
        product = line["product"]
        if product.id in seen:
            raise CheckoutError("That cart has the same part twice.")
        seen.add(product.id)
        try:
            record = require_sellable(product)
            unit_cents = open_price_cents(product)
        except NotForSale as exc:
            raise CheckoutError(exc.message) from exc
        prepared.append(
            {"product": product, "qty": qty, "record": record, "unit_cents": unit_cents}
        )
    return prepared


def _token_from_job(order):
    job = (
        Job.objects.filter(kind="send_order_confirmation", done_at__isnull=True)
        .filter(payload__order_id=order.id)
        .order_by("id")
        .first()
    )
    if job is None:
        return None
    return job.payload.get("token") or None


def _valid_key(key):
    if not key or len(key) > 80:
        return False
    return all(character.isalnum() or character in "-_" for character in key)


def _stripe_ready():
    secret = settings.STRIPE_SECRET_KEY
    return bool(secret) and not secret.startswith("sk_live_")


def _start_stripe(order, token):
    secret = settings.STRIPE_SECRET_KEY
    if secret.startswith("sk_live_"):
        return None, LIVE_KEY_REFUSED
    if not secret:
        return None, NOT_CONFIGURED
    if not token:
        return None, STRIPE_FAILED
    try:
        import stripe

        stripe.api_key = secret
        session = stripe.checkout.Session.create(
            mode="payment",
            client_reference_id=str(order.id),
            metadata={
                "order_id": str(order.id),
                "order_public_number": order.public_number,
                "total_cents": str(order.total_cents),
            },
            payment_intent_data={
                "metadata": {
                    "order_id": str(order.id),
                    "total_cents": str(order.total_cents),
                }
            },
            line_items=_stripe_line_items(order),
            success_url=_return_url(order, token),
            cancel_url=_return_url(order, token) + "?cancelled=1",
            expires_at=int(timezone.now().timestamp()) + settings.HOLD_MINUTES * 60,
            idempotency_key=order.idempotency_key,
        )
    except Exception:
        logger.error("Stripe checkout was not created for order %s", order.id)
        return None, STRIPE_FAILED

    Order.objects.filter(pk=order.pk, stripe_checkout_session_id__isnull=True).update(
        stripe_checkout_session_id=session.id
    )
    order.refresh_from_db()
    return session.url, None


def _retrieve_payment_url(order):
    try:
        import stripe

        stripe.api_key = settings.STRIPE_SECRET_KEY
        session = stripe.checkout.Session.retrieve(order.stripe_checkout_session_id)
        return session.url
    except Exception:
        logger.error("Stripe session could not be read for order %s", order.id)
        return None


def _stripe_line_items(order):
    items = []
    for line in order.lines.all():
        items.append(
            {
                "quantity": line.qty,
                "price_data": {
                    "currency": "usd",
                    "unit_amount": line.unit_price_cents,
                    "product_data": {"name": line.name_snapshot},
                },
            }
        )
    if order.shipping_cents:
        items.append(_flat_item("Shipping", order.shipping_cents))
    if order.tax_cents:
        items.append(_flat_item("Tax", order.tax_cents))
    return items


def _flat_item(name, cents):
    return {
        "quantity": 1,
        "price_data": {
            "currency": "usd",
            "unit_amount": cents,
            "product_data": {"name": name},
        },
    }


def _return_url(order, token):
    return f"{settings.SHOP_BASE_URL}/checkout/return/{order.public_number}/{token}/"


def describe_money(order):
    return {
        "subtotal": dollars(order.subtotal_cents),
        "shipping": dollars(order.shipping_cents),
        "tax": dollars(order.tax_cents),
        "total": dollars(order.total_cents),
    }
