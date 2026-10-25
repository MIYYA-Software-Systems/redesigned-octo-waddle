import pyotp
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models import F, Q


class NoDeleteQuerySet(models.QuerySet):
    def delete(self):
        raise PermissionError(f"{self.model.__name__} rows cannot be deleted.")


class AppendOnlyQuerySet(NoDeleteQuerySet):
    def update(self, **kwargs):
        raise PermissionError(f"{self.model.__name__} rows cannot be changed.")


class AppendOnlyModel(models.Model):
    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise PermissionError(f"{self.__class__.__name__} rows cannot be changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError(f"{self.__class__.__name__} rows cannot be deleted.")


class StaffUserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("An email is required.")
        if not password:
            raise ValueError("A password is required.")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        if not user.totp_secret:
            user.totp_secret = pyotp.random_base32()
        user.save(using=self._db)
        return user


class StaffUser(AbstractBaseUser):
    """Shop staff. Customers never get a row here, and there is no password for them."""

    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        STAFF = "staff", "Staff"

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STAFF)
    totp_secret = models.CharField(max_length=64)
    is_active = models.BooleanField(default=True)
    last_login = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []
    objects = StaffUserManager()

    def __str__(self):
        return self.email


class Location(models.Model):
    """One shelf. Version 1 uses the label main."""

    name = models.CharField(max_length=80, unique=True)

    def __str__(self):
        return self.name


class Brand(models.Model):
    """A manufacturer name. A row here does not load that manufacturer's catalog."""

    class Kind(models.TextChoices):
        FILTER_MAKER = "filter_maker", "Filter maker"
        ENGINE_MAKER = "engine_maker", "Engine maker"

    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=80, unique=True)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    in_starter_set = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class DataRights(models.Model):
    """Permission to show a brand. A manufacturer record cannot be published without one."""

    class Mode(models.TextChoices):
        STORE = "store", "Store"
        LIVE_ONLY = "live_only", "Live only"
        BLOCKED = "blocked", "Blocked"

    class Rank(models.TextChoices):
        SHELF_SAMPLE = "shelf_sample", "shelf sample"
        SAMPLE_FIXTURE = "sample_fixture", "sample fixture"
        OFFICIAL_MANUFACTURER = "official_manufacturer", "official manufacturer"
        LICENSED_AGGREGATOR = "licensed_aggregator", "licensed aggregator"

    class SourceType(models.TextChoices):
        SHELF_SAMPLE = "shelf_sample", "shelf sample"
        SAMPLE_LIVE = "sample_live", "sample live fixture"

    brand = models.ForeignKey(Brand, related_name="rights", on_delete=models.PROTECT)
    grantor = models.CharField(max_length=200)
    source_name = models.CharField(max_length=200)
    adapter_name = models.CharField(max_length=80)
    source_type = models.CharField(max_length=40, choices=SourceType.choices)
    mode = models.CharField(max_length=20, choices=Mode.choices)
    rank = models.CharField(max_length=40, choices=Rank.choices)
    allows_identity = models.BooleanField(default=False)
    allows_published_specs = models.BooleanField(default=False)
    allows_fitment = models.BooleanField(default=False)
    allows_interchange = models.BooleanField(default=False)
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)
    refresh_interval_days = models.PositiveIntegerField(null=True, blank=True)
    citation = models.TextField()
    turned_on_by = models.ForeignKey(
        StaffUser, null=True, blank=True, on_delete=models.PROTECT
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NoDeleteQuerySet.as_manager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(adapter_name="shelf_sample", mode="store")
                    | Q(adapter_name="sample_live", mode="live_only")
                ),
                name="adapter_mode_pair",
            ),
        ]

    def save(self, *args, **kwargs):
        from .services.adapters import assert_adapter_selectable

        assert_adapter_selectable(self.adapter_name, self.mode)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("DataRights rows cannot be deleted.")


class PartNumber(models.Model):
    """The number on a box, tied to one brand. Not public by itself."""

    brand = models.ForeignKey(Brand, related_name="part_numbers", on_delete=models.PROTECT)
    raw_number = models.CharField(max_length=80)
    normalized_number = models.CharField(max_length=80)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["brand", "normalized_number"],
                name="uniq_brand_normalized_number",
            ),
        ]
        indexes = [
            models.Index(fields=["normalized_number"], name="partnumber_normalized_idx"),
        ]

    def __str__(self):
        return f"{self.brand} {self.raw_number}"


class ReferenceFilter(models.Model):
    """A manufacturer record we are allowed to keep. It has no price and no stock."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        WITHDRAWN = "withdrawn", "Withdrawn"

    class SpecsOrigin(models.TextChoices):
        SHELF_SAMPLE = "shelf_sample", "read from our shelf sample"
        MANUFACTURER = "manufacturer", "manufacturer"

    part_number = models.OneToOneField(
        PartNumber, related_name="reference_filter", on_delete=models.PROTECT
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    data_rights = models.ForeignKey(
        DataRights, null=True, blank=True, related_name="records", on_delete=models.PROTECT
    )
    retrieved_at = models.DateTimeField(null=True, blank=True)
    filter_type = models.CharField(max_length=40, blank=True)
    specs_origin = models.CharField(max_length=40, choices=SpecsOrigin.choices, blank=True)
    spec_note = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        StaffUser, null=True, blank=True, related_name="reviewed_records", on_delete=models.PROTECT
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="published") | Q(data_rights__isnull=False),
                name="published_requires_rights",
            ),
        ]


class Product(models.Model):
    """A filter we sell. It points at the number printed on that box."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        DISCONTINUED = "discontinued", "Discontinued"

    sku = models.CharField(max_length=40, unique=True)
    brand = models.ForeignKey(Brand, related_name="products", on_delete=models.PROTECT)
    name = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    primary_part_number = models.ForeignKey(
        PartNumber, related_name="products", on_delete=models.PROTECT
    )
    weight_grams = models.PositiveIntegerField(null=True, blank=True)
    length_mm = models.PositiveIntegerField(null=True, blank=True)
    width_mm = models.PositiveIntegerField(null=True, blank=True)
    height_mm = models.PositiveIntegerField(null=True, blank=True)

    def __str__(self):
        return self.name


class FilterSpec(models.Model):
    """Our notes for the box we ship. These are not a manufacturer's catalog specs."""

    class FilterType(models.TextChoices):
        OIL = "oil", "Oil"
        FUEL = "fuel", "Fuel"
        AIR = "air", "Air"
        HYDRAULIC = "hydraulic", "Hydraulic"
        COOLANT = "coolant", "Coolant"
        OTHER = "other", "Other"

    class Tri(models.TextChoices):
        YES = "yes", "Yes"
        NO = "no", "No"
        UNKNOWN = "unknown", "Unknown"

    product = models.OneToOneField(Product, related_name="our_spec", on_delete=models.PROTECT, primary_key=True)
    filter_type = models.CharField(max_length=20, choices=FilterType.choices)
    micron_rating = models.CharField(max_length=40, blank=True)
    thread = models.CharField(max_length=80, blank=True)
    seal = models.CharField(max_length=80, blank=True)
    outer_diameter_mm = models.PositiveIntegerField(null=True, blank=True)
    inner_diameter_mm = models.PositiveIntegerField(null=True, blank=True)
    height_mm = models.PositiveIntegerField(null=True, blank=True)
    bypass_valve = models.CharField(max_length=10, choices=Tri.choices, default=Tri.UNKNOWN)
    anti_drainback = models.CharField(max_length=10, choices=Tri.choices, default=Tri.UNKNOWN)


class Price(models.Model):
    """Retail price in integer cents. The open row has an empty valid_to."""

    product = models.ForeignKey(Product, related_name="prices", on_delete=models.PROTECT)
    amount_cents = models.PositiveIntegerField()
    currency = models.CharField(max_length=3, default="USD")
    valid_from = models.DateTimeField()
    valid_to = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product"],
                condition=Q(valid_to__isnull=True),
                name="one_open_price_per_product",
            ),
            models.CheckConstraint(condition=Q(currency="USD"), name="price_usd_only"),
        ]


class InventoryBalance(models.Model):
    product = models.ForeignKey(Product, related_name="balances", on_delete=models.PROTECT)
    location = models.ForeignKey(Location, related_name="balances", on_delete=models.PROTECT)
    qty_on_hand = models.IntegerField()
    qty_reserved = models.IntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "location"],
                name="one_balance_per_location",
            ),
            models.CheckConstraint(condition=Q(qty_on_hand__gte=0), name="on_hand_nonneg"),
            models.CheckConstraint(condition=Q(qty_reserved__gte=0), name="reserved_nonneg"),
            models.CheckConstraint(
                condition=Q(qty_reserved__lte=F("qty_on_hand")),
                name="reserved_lte_on_hand",
            ),
        ]

    @property
    def available(self):
        return self.qty_on_hand - self.qty_reserved


class Customer(models.Model):
    """A guest buyer. No password in this version."""

    email = models.EmailField()
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Cart(models.Model):
    """Intent to buy. Adding a line does not hold stock."""

    session_key = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class CartLine(models.Model):
    cart = models.ForeignKey(Cart, related_name="lines", on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    qty = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["cart", "product"], name="one_line_per_product"),
            models.CheckConstraint(condition=Q(qty__gte=1) & Q(qty__lte=99), name="cart_qty_range"),
        ]


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING_PAYMENT = "pending_payment", "Waiting for payment"
        PAID = "paid", "Paid"
        PAID_NEEDS_REVIEW = "paid_needs_review", "Paid, needs review"
        PICKING = "picking", "Picking"
        SHIPPED = "shipped", "Shipped"
        CANCELLED = "cancelled", "Cancelled"
        REFUNDED = "refunded", "Refunded"

    public_number = models.CharField(max_length=32, unique=True)
    idempotency_key = models.CharField(max_length=80, unique=True)
    access_token_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.PENDING_PAYMENT)
    currency = models.CharField(max_length=3, default="USD")
    subtotal_cents = models.PositiveIntegerField()
    shipping_cents = models.PositiveIntegerField(default=0)
    tax_cents = models.PositiveIntegerField(default=0)
    total_cents = models.PositiveIntegerField()
    email = models.EmailField()
    customer = models.ForeignKey(Customer, related_name="orders", on_delete=models.PROTECT)
    ship_name = models.CharField(max_length=120)
    ship_line1 = models.CharField(max_length=200)
    ship_line2 = models.CharField(max_length=200, blank=True)
    ship_city = models.CharField(max_length=120)
    ship_region = models.CharField(max_length=80)
    ship_postal_code = models.CharField(max_length=20)
    ship_country = models.CharField(max_length=2, default="US")
    stripe_checkout_session_id = models.CharField(max_length=255, null=True, blank=True, unique=True)
    stripe_payment_intent_id = models.CharField(max_length=255, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(currency="USD"), name="order_usd_only"),
            models.CheckConstraint(condition=Q(ship_country="US"), name="order_us_only"),
            models.CheckConstraint(
                condition=Q(total_cents=F("subtotal_cents") + F("shipping_cents") + F("tax_cents")),
                name="order_total_adds_up",
            ),
        ]
        indexes = [
            models.Index(fields=["status"], name="order_status_idx"),
        ]


class OrderLine(models.Model):
    order = models.ForeignKey(Order, related_name="lines", on_delete=models.PROTECT)
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    shown_reference_filter = models.ForeignKey(ReferenceFilter, on_delete=models.PROTECT)
    sku_snapshot = models.CharField(max_length=40)
    name_snapshot = models.CharField(max_length=200)
    unit_price_cents = models.PositiveIntegerField()
    qty = models.PositiveIntegerField()
    line_total_cents = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(qty__gte=1), name="order_line_qty"),
            models.CheckConstraint(
                condition=Q(line_total_cents=F("unit_price_cents") * F("qty")),
                name="order_line_total",
            ),
        ]


class InventoryReservation(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        COMMITTED = "committed", "Committed"
        RELEASED = "released", "Released"

    product = models.ForeignKey(Product, related_name="reservations", on_delete=models.PROTECT)
    order = models.ForeignKey(Order, related_name="reservations", on_delete=models.PROTECT)
    qty = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "expires_at"], name="reservation_expiry_idx"),
        ]


class InventoryMovement(AppendOnlyModel):
    """Append-only stock ledger. Corrections are new rows."""

    class Reason(models.TextChoices):
        RECEIVE = "receive", "Receive"
        RESERVE = "reserve", "Reserve"
        COMMIT = "commit", "Commit"
        RELEASE = "release", "Release"
        ADJUST = "adjust", "Adjust"
        RETURN_TO_STOCK = "return_to_stock", "Return to stock"
        SCRAP = "scrap", "Scrap"

    product = models.ForeignKey(Product, related_name="movements", on_delete=models.PROTECT)
    qty_delta = models.IntegerField()
    reason = models.CharField(max_length=32, choices=Reason.choices)
    order = models.ForeignKey(Order, null=True, blank=True, on_delete=models.PROTECT)
    staff = models.ForeignKey(StaffUser, null=True, blank=True, on_delete=models.PROTECT)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Payment(AppendOnlyModel):
    """A payment notice from Stripe. The card number is never stored."""

    class Status(models.TextChoices):
        PAID = "paid", "Paid"
        NEEDS_REVIEW = "needs_review", "Needs review"

    order = models.ForeignKey(Order, related_name="payments", on_delete=models.PROTECT)
    provider = models.CharField(max_length=40, default="stripe")
    provider_event_id = models.CharField(max_length=255, unique=True)
    amount_cents = models.PositiveIntegerField()
    currency = models.CharField(max_length=3, default="USD")
    status = models.CharField(max_length=32, choices=Status.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(currency="USD"), name="payment_usd_only"),
        ]


class Shipment(models.Model):
    """A tracking number typed by staff. This version does not buy labels."""

    class Status(models.TextChoices):
        SHIPPED = "shipped", "Shipped"

    order = models.ForeignKey(Order, related_name="shipments", on_delete=models.PROTECT)
    carrier = models.CharField(max_length=80)
    service = models.CharField(max_length=80, blank=True)
    tracking_number = models.CharField(max_length=120)
    shipped_at = models.DateTimeField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SHIPPED)


class WebhookEvent(models.Model):
    provider = models.CharField(max_length=40)
    event_id = models.CharField(max_length=255)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    result = models.CharField(max_length=32)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "event_id"], name="uniq_webhook_event"),
        ]


class Job(models.Model):
    """Work the customer should not wait for, such as email. The worker command runs these."""

    kind = models.CharField(max_length=80)
    payload = models.JSONField(default=dict)
    run_after = models.DateTimeField()
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    done_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["done_at", "run_after"], name="job_due_idx"),
        ]


class AuditLog(AppendOnlyModel):
    """Append-only record of staff actions."""

    staff = models.ForeignKey(StaffUser, null=True, blank=True, on_delete=models.PROTECT)
    action = models.CharField(max_length=80)
    table_name = models.CharField(max_length=80)
    row_id = models.BigIntegerField()
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class ShopSetting(models.Model):
    """Flat shipping and tax, in cents. Both stay 0 until you set them."""

    shipping_cents = models.PositiveIntegerField(default=0)
    tax_cents = models.PositiveIntegerField(default=0)
    next_order_number = models.PositiveIntegerField(default=1000)

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)


class RateLimit(models.Model):
    action = models.CharField(max_length=40)
    ip = models.CharField(max_length=64)
    window_start = models.DateTimeField()
    hits = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["action", "ip"], name="one_rate_bucket"),
        ]
