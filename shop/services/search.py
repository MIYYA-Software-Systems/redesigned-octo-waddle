from django.db.models import Q
from django.utils import timezone

from ..models import DataRights, ReferenceFilter
from .adapters import FORBIDDEN_ADAPTERS, live_fixture
from .catalog import NotForSale, available_qty, open_price_cents, published_record_for_product, rights_in_force
from .normalize import normalize_part_number


def search_numbers(raw_query, brand=None):
    """Public lookup. Drafts stay hidden. Live-only answers are not stored."""
    normalized = normalize_part_number(raw_query)
    stored = []
    live = []
    if not normalized:
        return {"normalized": "", "stored": stored, "live": live}

    records = (
        ReferenceFilter.objects.filter(
            status=ReferenceFilter.Status.PUBLISHED,
            part_number__normalized_number=normalized,
            data_rights__mode=DataRights.Mode.STORE,
            data_rights__allows_identity=True,
        )
        .filter(Q(data_rights__ends_on__isnull=True) | Q(data_rights__ends_on__gte=timezone.localdate()))
        .filter(data_rights__starts_on__lte=timezone.localdate())
        .select_related("part_number__brand", "data_rights")
    )
    if brand is not None:
        records = records.filter(part_number__brand=brand)

    for record in records:
        if record.data_rights.brand_id != record.part_number.brand_id:
            continue
        if not rights_in_force(record.data_rights):
            continue
        stored.append(_stored_hit(record))

    rights_rows = DataRights.objects.filter(
        mode=DataRights.Mode.LIVE_ONLY,
        allows_identity=True,
        adapter_name="sample_live",
    ).select_related("brand")
    if brand is not None:
        rights_rows = rights_rows.filter(brand=brand)
    for rights in rights_rows:
        if rights.adapter_name in FORBIDDEN_ADAPTERS:
            continue
        if not rights_in_force(rights):
            continue
        answer = live_fixture(rights.adapter_name, normalized, rights.brand.name)
        if answer is not None:
            live.append(answer)
    return {"normalized": normalized, "stored": stored, "live": live}


def _stored_hit(record):
    part = record.part_number
    product = None
    price_cents = None
    available = None
    for candidate in part.products.all():
        if published_record_for_product(candidate) is None:
            continue
        if candidate.status != "active":
            continue
        product = candidate
        try:
            price_cents = open_price_cents(candidate)
        except NotForSale:
            continue
        available = available_qty(candidate)
        break
    our_notes = []
    if product is not None and hasattr(product, "our_spec"):
        our_notes = _our_notes(product.our_spec)
    return {
        "brand_name": part.brand.name,
        "raw_number": part.raw_number,
        "filter_type": record.filter_type,
        "reviewed_at": record.reviewed_at,
        "source_type": record.data_rights.source_type,
        "specs_origin": record.specs_origin,
        "spec_note": record.spec_note,
        "product": product,
        "price_cents": price_cents,
        "available": available,
        "our_notes": our_notes,
    }


def _our_notes(spec):
    notes = []
    if spec.filter_type:
        notes.append(("Filter type", spec.get_filter_type_display()))
    if spec.thread:
        notes.append(("Thread", spec.thread))
    if spec.seal:
        notes.append(("Seal", spec.seal))
    if spec.micron_rating:
        notes.append(("Micron rating", spec.micron_rating))
    if spec.outer_diameter_mm:
        notes.append(("Outer diameter", f"{spec.outer_diameter_mm} mm"))
    if spec.inner_diameter_mm:
        notes.append(("Inner diameter", f"{spec.inner_diameter_mm} mm"))
    if spec.height_mm:
        notes.append(("Height", f"{spec.height_mm} mm"))
    if spec.bypass_valve in ("yes", "no"):
        notes.append(("Bypass valve", spec.get_bypass_valve_display()))
    if spec.anti_drainback in ("yes", "no"):
        notes.append(("Anti-drainback", spec.get_anti_drainback_display()))
    return notes
