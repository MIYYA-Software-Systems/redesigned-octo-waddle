import hashlib
import hmac
import json
import time

import pyotp
from django.utils import timezone

from shop.models import (
    Brand,
    DataRights,
    FilterSpec,
    InventoryBalance,
    InventoryMovement,
    Location,
    PartNumber,
    Price,
    Product,
    ReferenceFilter,
    StaffUser,
)
from shop.services.checkout import ShipTo, start_checkout
from shop.services.normalize import normalize_part_number

BUYER = ShipTo(
    email="buyer@example.com",
    name="Buyer Example",
    phone="",
    line1="1 Sample Street",
    line2="",
    city="Town",
    region="TX",
    postal_code="73301",
)


def ship_to(**overrides):
    data = {
        "email": BUYER.email,
        "name": BUYER.name,
        "phone": BUYER.phone,
        "line1": BUYER.line1,
        "line2": BUYER.line2,
        "city": BUYER.city,
        "region": BUYER.region,
        "postal_code": BUYER.postal_code,
    }
    data.update(overrides)
    return ShipTo(**data)


def make_staff(email="owner@example.com", password="Warehouse-Filter-9"):
    return StaffUser.objects.create_user(
        email=email,
        password=password,
        role=StaffUser.Role.OWNER,
    )


def login_staff(client, user=None, password="Warehouse-Filter-9"):
    user = user or make_staff()
    client.post("/staff/login/", {"email": user.email, "password": password})
    code = pyotp.TOTP(user.totp_secret).now()
    response = client.post("/staff/totp/", {"code": code})
    return user, response


def make_priced_product(*, sku, raw_number, price_cents, stock, name):
    brand = Brand.objects.get(slug="samplebox")
    rights = DataRights.objects.get(brand=brand, adapter_name="shelf_sample")
    part = PartNumber.objects.create(
        brand=brand,
        raw_number=raw_number,
        normalized_number=normalize_part_number(raw_number),
    )
    ReferenceFilter.objects.create(
        part_number=part,
        status=ReferenceFilter.Status.PUBLISHED,
        data_rights=rights,
        retrieved_at=timezone.now(),
        filter_type="oil",
        specs_origin=ReferenceFilter.SpecsOrigin.SHELF_SAMPLE,
        spec_note="Sample data.",
        reviewed_at=timezone.now(),
    )
    product = Product.objects.create(
        sku=sku,
        brand=brand,
        name=name,
        status=Product.Status.ACTIVE,
        primary_part_number=part,
    )
    FilterSpec.objects.create(product=product, filter_type=FilterSpec.FilterType.OIL)
    Price.objects.create(
        product=product,
        amount_cents=price_cents,
        currency="USD",
        valid_from=timezone.now(),
    )
    location = Location.objects.get(name="main")
    InventoryBalance.objects.create(
        product=product,
        location=location,
        qty_on_hand=stock,
        qty_reserved=0,
    )
    InventoryMovement.objects.create(
        product=product,
        qty_delta=stock,
        reason=InventoryMovement.Reason.RECEIVE,
        note="Test stock.",
    )
    return product


def place_order(product, qty=1, key="order-key-1", email="buyer@example.com"):
    return start_checkout(
        idempotency_key=key,
        ship_to=ship_to(email=email),
        lines=[{"product": product, "qty": qty}],
    )


def signed_event(order, event_id, amount_cents=None, secret="whsec_unit_test", currency="usd"):
    payload = {
        "id": event_id,
        "object": "event",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": order.stripe_checkout_session_id or "cs_test_from_webhook",
                "object": "checkout.session",
                "client_reference_id": str(order.id),
                "amount_total": order.total_cents if amount_cents is None else amount_cents,
                "currency": currency,
                "payment_intent": f"pi_{event_id}",
                "payment_status": "paid",
                "metadata": {"order_id": str(order.id), "total_cents": str(order.total_cents)},
            }
        },
    }
    body = json.dumps(payload).encode("utf-8")
    timestamp = int(time.time())
    signed = f"{timestamp}.{body.decode('utf-8')}"
    digest = hmac.new(secret.encode("utf-8"), signed.encode("utf-8"), hashlib.sha256).hexdigest()
    header = f"t={timestamp},v1={digest}"
    return body, header
