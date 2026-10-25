from datetime import datetime, timezone as datetime_timezone

from django.utils import timezone

from .models import (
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
    ShopSetting,
)
from .services.normalize import normalize_part_number

REVIEWED_AT = datetime(2026, 1, 15, tzinfo=datetime_timezone.utc)

STARTER_BRANDS = (
    ("Fleetguard", "fleetguard", Brand.Kind.FILTER_MAKER),
    ("Donaldson", "donaldson", Brand.Kind.FILTER_MAKER),
    ("Baldwin", "baldwin", Brand.Kind.FILTER_MAKER),
    ("Wix", "wix", Brand.Kind.FILTER_MAKER),
    ("Mann-Filter", "mann-filter", Brand.Kind.FILTER_MAKER),
    ("Parker Racor", "parker-racor", Brand.Kind.FILTER_MAKER),
    ("Caterpillar", "caterpillar", Brand.Kind.FILTER_MAKER),
    ("Luberfiner", "luberfiner", Brand.Kind.FILTER_MAKER),
    ("Hastings", "hastings", Brand.Kind.FILTER_MAKER),
    ("Cummins", "cummins", Brand.Kind.ENGINE_MAKER),
    ("Detroit Diesel", "detroit-diesel", Brand.Kind.ENGINE_MAKER),
    ("PACCAR", "paccar", Brand.Kind.ENGINE_MAKER),
    ("Volvo", "volvo", Brand.Kind.ENGINE_MAKER),
    ("Mack", "mack", Brand.Kind.ENGINE_MAKER),
    ("John Deere", "john-deere", Brand.Kind.ENGINE_MAKER),
    ("International", "international", Brand.Kind.ENGINE_MAKER),
    ("Komatsu", "komatsu", Brand.Kind.ENGINE_MAKER),
)


def load_sample_data():
    """Invented sample filters. These are not a real manufacturer catalog."""
    location, _created = Location.objects.get_or_create(name="main")
    ShopSetting.objects.get_or_create(
        pk=1,
        defaults={"shipping_cents": 0, "tax_cents": 0, "next_order_number": 1000},
    )
    for name, slug, kind in STARTER_BRANDS:
        Brand.objects.get_or_create(
            slug=slug,
            defaults={"name": name, "kind": kind, "in_starter_set": True},
        )

    brand, _created = Brand.objects.get_or_create(
        slug="samplebox",
        defaults={
            "name": "Samplebox Filters",
            "kind": Brand.Kind.FILTER_MAKER,
            "in_starter_set": False,
        },
    )
    rights, _created = DataRights.objects.get_or_create(
        brand=brand,
        adapter_name="shelf_sample",
        defaults={
            "grantor": "Shelf sample in our stock",
            "source_name": "Shelf sample",
            "source_type": DataRights.SourceType.SHELF_SAMPLE,
            "mode": DataRights.Mode.STORE,
            "rank": DataRights.Rank.SHELF_SAMPLE,
            "allows_identity": True,
            "allows_published_specs": False,
            "allows_fitment": False,
            "allows_interchange": False,
            "starts_on": REVIEWED_AT.date(),
            "ends_on": None,
            "citation": "Stock record for the sample filters at location main.",
        },
    )

    stocked_part = _part(brand, "SB-1001")
    _record(
        stocked_part,
        rights,
        status=ReferenceFilter.Status.PUBLISHED,
        filter_type="oil",
        spec_note="Sample data.",
    )
    product, _created = Product.objects.get_or_create(
        sku="SAMPLE-SB-1001",
        defaults={
            "brand": brand,
            "name": "Samplebox oil filter SB-1001 (sample data)",
            "status": Product.Status.ACTIVE,
            "primary_part_number": stocked_part,
            "weight_grams": 400,
            "length_mm": 100,
            "width_mm": 100,
            "height_mm": 150,
        },
    )
    FilterSpec.objects.get_or_create(
        product=product,
        defaults={
            "filter_type": FilterSpec.FilterType.OIL,
            "thread": "SAMPLE-THREAD",
            "outer_diameter_mm": 100,
            "inner_diameter_mm": 40,
            "height_mm": 150,
        },
    )
    Price.objects.get_or_create(
        product=product,
        valid_to=None,
        defaults={"amount_cents": 2495, "currency": "USD", "valid_from": timezone.now()},
    )
    balance, created_balance = InventoryBalance.objects.get_or_create(
        product=product,
        location=location,
        defaults={"qty_on_hand": 8, "qty_reserved": 0},
    )
    if created_balance:
        InventoryMovement.objects.create(
            product=product,
            qty_delta=8,
            reason=InventoryMovement.Reason.RECEIVE,
            note="Sample stock at location main.",
        )

    unstocked = _part(brand, "SB-2204")
    _record(
        unstocked,
        rights,
        status=ReferenceFilter.Status.PUBLISHED,
        filter_type="fuel",
        spec_note="Sample data, not for sale.",
    )
    draft = _part(brand, "SB-DRAFT")
    _record(
        draft,
        rights,
        status=ReferenceFilter.Status.DRAFT,
        filter_type="oil",
        spec_note="draft-only spec text",
    )
    return {"brand": brand, "product": product, "location": location}


def _part(brand, raw_number):
    part, _created = PartNumber.objects.get_or_create(
        brand=brand,
        normalized_number=normalize_part_number(raw_number),
        defaults={"raw_number": raw_number},
    )
    return part


def _record(part, rights, status, filter_type, spec_note):
    record, _created = ReferenceFilter.objects.get_or_create(
        part_number=part,
        defaults={
            "status": status,
            "data_rights": rights,
            "retrieved_at": REVIEWED_AT,
            "filter_type": filter_type,
            "specs_origin": ReferenceFilter.SpecsOrigin.SHELF_SAMPLE,
            "spec_note": spec_note,
            "reviewed_at": REVIEWED_AT if status == ReferenceFilter.Status.PUBLISHED else None,
        },
    )
    return record
