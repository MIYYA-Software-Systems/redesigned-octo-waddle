from django.utils import timezone

from ..models import DataRights, InventoryBalance, Location, Price, Product, ReferenceFilter


class NotForSale(Exception):
    def __init__(self, message="That part is not for sale."):
        super().__init__(message)
        self.message = message


def rights_in_force(rights, today=None):
    today = today or timezone.localdate()
    if rights.starts_on and rights.starts_on > today:
        return False
    if rights.ends_on and rights.ends_on < today:
        return False
    if rights.mode == DataRights.Mode.BLOCKED:
        return False
    return True


def published_record_for_product(product):
    part = product.primary_part_number
    record = getattr(part, "reference_filter", None)
    if record is None or record.status != ReferenceFilter.Status.PUBLISHED:
        return None
    rights = record.data_rights
    if rights is None or rights.brand_id != product.brand_id or rights.brand_id != part.brand_id:
        return None
    if rights.mode != DataRights.Mode.STORE or not rights.allows_identity:
        return None
    if not rights_in_force(rights):
        return None
    if product.brand_id != part.brand_id:
        return None
    return record


def require_sellable(product):
    if product.status != Product.Status.ACTIVE:
        raise NotForSale()
    record = published_record_for_product(product)
    if record is None:
        raise NotForSale()
    return record


def open_price_cents(product):
    price = (
        Price.objects.filter(product=product, valid_to__isnull=True, currency="USD")
        .order_by("-valid_from")
        .first()
    )
    if price is None:
        raise NotForSale("This part has no price in the database.")
    return price.amount_cents


def available_qty(product, location=None):
    if location is None:
        location = Location.objects.filter(name="main").first()
    if location is None:
        return 0
    balance = InventoryBalance.objects.filter(product=product, location=location).first()
    if balance is None:
        return 0
    return balance.qty_on_hand - balance.qty_reserved
