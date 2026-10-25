import os
import re
import subprocess
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from shop.models import (
    AuditLog,
    Brand,
    DataRights,
    InventoryMovement,
    PartNumber,
    Payment,
    ReferenceFilter,
)
from shop.sample_data import load_sample_data
from shop.services.adapters import FORBIDDEN_ADAPTERS
from shop.tests.support import login_staff, make_staff, place_order, signed_event

ROOT = Path(settings.BASE_DIR)
CARD_WORDS = ("cardnumber", "card_number", "card-number", "cvc", "cvv", "cc-number", "ccnumber")


@override_settings(STRIPE_SECRET_KEY="", STRIPE_WEBHOOK_SECRET="")
class SecurityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        load_sample_data()

    def test_database_is_postgresql(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.assertIn("postgresql", settings.DATABASES["default"]["ENGINE"])

    def test_live_only_search_shows_the_answer_and_stores_nothing(self):
        before_parts = PartNumber.objects.count()
        before_records = ReferenceFilter.objects.count()
        brand = Brand.objects.create(
            name="Sample Live Filters",
            slug="sample-live",
            kind=Brand.Kind.FILTER_MAKER,
            in_starter_set=False,
        )
        DataRights.objects.create(
            brand=brand,
            grantor="Sample fixture",
            source_name="Sample Live",
            adapter_name="sample_live",
            source_type=DataRights.SourceType.SAMPLE_LIVE,
            mode=DataRights.Mode.LIVE_ONLY,
            rank=DataRights.Rank.SAMPLE_FIXTURE,
            allows_identity=True,
            starts_on=timezone.localdate(),
            citation="Invented fixture. Not a manufacturer catalog.",
        )
        response = self.client.get(reverse("search"), {"q": "SAMPLELIVE1"})
        self.assertContains(response, "Asked Sample Live just now. We are not keeping a copy.")
        self.assertContains(response, "Sample Live Filters")
        self.assertNotContains(response, "Add to cart")
        self.assertEqual(PartNumber.objects.count(), before_parts)
        self.assertEqual(ReferenceFilter.objects.count(), before_records)
        self.assertFalse(PartNumber.objects.filter(normalized_number="SAMPLELIVE1").exists())
        self.assertFalse(PartNumber.objects.filter(normalized_number="SLIVE1").exists())
        live_rights = DataRights.objects.get(adapter_name="sample_live")
        stray = PartNumber.objects.create(
            brand=brand,
            raw_number="SLIVE-1",
            normalized_number="SLIVE1",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ReferenceFilter.objects.create(
                    part_number=stray,
                    status=ReferenceFilter.Status.PUBLISHED,
                    data_rights=live_rights,
                )

    def test_forbidden_source_cannot_be_selected(self):
        brand = Brand.objects.get(slug="baldwin")
        for adapter_name in ("baldwin_cross_reference", "donaldson_shop", "cummins_parts", "wix_lookup", "fleetguard_catalog"):
            self.assertIn(adapter_name, FORBIDDEN_ADAPTERS)
            with self.assertRaises(ValidationError):
                DataRights.objects.create(
                    brand=brand,
                    grantor="Nobody",
                    source_name="Forbidden",
                    adapter_name=adapter_name,
                    source_type=DataRights.SourceType.SHELF_SAMPLE,
                    mode=DataRights.Mode.STORE,
                    rank=DataRights.Rank.OFFICIAL_MANUFACTURER,
                    allows_identity=True,
                    starts_on=timezone.localdate(),
                    citation="Must not be stored.",
                )

    def test_database_rejects_a_published_record_without_in_force_rights(self):
        brand = Brand.objects.get(slug="samplebox")
        part = PartNumber.objects.create(brand=brand, raw_number="SB-NORIGHTS", normalized_number="SBNORIGHTS")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ReferenceFilter.objects.create(part_number=part, status=ReferenceFilter.Status.PUBLISHED)
        other = Brand.objects.get(slug="baldwin")
        foreign_part = PartNumber.objects.create(
            brand=other, raw_number="SB-OTHER", normalized_number="SBOTHER"
        )
        rights = DataRights.objects.get(adapter_name="shelf_sample")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ReferenceFilter.objects.create(
                    part_number=foreign_part,
                    status=ReferenceFilter.Status.PUBLISHED,
                    data_rights=rights,
                    filter_type="oil",
                )
        expired = DataRights.objects.create(
            brand=brand,
            grantor="Shelf sample in our stock",
            source_name="Shelf sample",
            adapter_name="shelf_sample",
            source_type=DataRights.SourceType.SHELF_SAMPLE,
            mode=DataRights.Mode.STORE,
            rank=DataRights.Rank.SHELF_SAMPLE,
            allows_identity=True,
            starts_on=timezone.localdate() - timedelta(days=10),
            ends_on=timezone.localdate() - timedelta(days=1),
            citation="Expired sample rights.",
        )
        expired_part = PartNumber.objects.create(
            brand=brand, raw_number="SB-EXPIRED", normalized_number="SBEXPIRED"
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ReferenceFilter.objects.create(
                    part_number=expired_part,
                    status=ReferenceFilter.Status.PUBLISHED,
                    data_rights=expired,
                )

    def test_customer_session_is_refused_on_staff_pages(self):
        from shop.models import Product

        product = Product.objects.get(sku="SAMPLE-SB-1001")
        self.client.post(reverse("cart_add"), {"product_id": product.id, "qty": 1})
        orders = self.client.get(reverse("staff_orders"))
        catalog = self.client.get(reverse("staff_catalog"))
        self.assertEqual(orders.status_code, 403)
        self.assertEqual(catalog.status_code, 403)
        self.assertContains(orders, "A customer session cannot open it", status_code=403)
        self.assertNotContains(catalog, "draft-only spec text", status_code=403)
        self.assertEqual(self.client.get(reverse("staff_login")).status_code, 200)
        user, response = login_staff(self.client)
        self.assertEqual(response.status_code, 302)
        catalog = self.client.get(reverse("staff_catalog"))
        self.assertEqual(catalog.status_code, 200)
        self.assertContains(catalog, "draft-only spec text")
        self.assertContains(catalog, "shelf sample")
        self.assertEqual(user.email, "owner@example.com")

    def test_staff_login_requires_the_authenticator_code(self):
        user = make_staff(email="second@example.com")
        self.client.post("/staff/login/", {"email": user.email, "password": "Warehouse-Filter-9"})
        self.assertEqual(self.client.get(reverse("staff_orders")).status_code, 403)
        bad = self.client.post("/staff/totp/", {"code": "000000"})
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, "That code was not accepted")
        self.assertEqual(self.client.get(reverse("staff_orders")).status_code, 403)

    def test_csrf_is_required_on_checkout_and_staff_forms(self):
        client = Client(enforce_csrf_checks=True)
        checkout = client.post(
            reverse("checkout"),
            {
                "idempotency_key": "csrf-key",
                "email": "buyer@example.com",
                "name": "Buyer",
                "line1": "1 Sample Street",
                "city": "Town",
                "region": "TX",
                "postal_code": "73301",
            },
        )
        self.assertEqual(checkout.status_code, 403)
        login = client.post("/staff/login/", {"email": "owner@example.com", "password": "Warehouse-Filter-9"})
        self.assertEqual(login.status_code, 403)
        ship = client.post(
            reverse("staff_ship", args=[1]),
            {"carrier": "Example", "tracking_number": "ABC", "service": ""},
        )
        self.assertEqual(ship.status_code, 403)

    def test_pages_have_no_card_field(self):
        from shop.models import Product

        product = Product.objects.get(sku="SAMPLE-SB-1001")
        pages = [
            self.client.get(reverse("home")),
            self.client.get(reverse("search"), {"q": "SB-1001"}),
            self.client.get(reverse("cart")),
            self.client.get(reverse("staff_login")),
        ]
        self.client.post(reverse("cart_add"), {"product_id": product.id, "qty": 1})
        pages.append(self.client.get(reverse("checkout")))
        result = place_order(product, key="card-field-order")
        pages.append(self.client.get(reverse("order_detail", args=[result.order.public_number, result.token])))
        pages.append(self.client.get(reverse("checkout_return", args=[result.order.public_number, result.token])))
        for response in pages:
            self.assert_no_card_field(response.content.decode())

    def assert_no_card_field(self, html):
        tags = re.findall(r"<(?:input|textarea|select)\b[^>]*>", html, flags=re.I)
        for tag in tags:
            lowered = tag.lower()
            for word in CARD_WORDS:
                self.assertNotIn(word, lowered, tag)

    def test_part_number_script_is_shown_as_text(self):
        response = self.client.get(reverse("search"), {"q": "<script>alert(1)</script>"})
        self.assertNotContains(response, "<script>alert")
        self.assertContains(response, "Not on file")

    def test_bad_webhook_signature_is_rejected(self):
        from shop.models import Product

        product = Product.objects.get(sku="SAMPLE-SB-1001")
        result = place_order(product, key="bad-signature")
        body, _header = signed_event(result.order, "evt_bad")
        missing = self.client.generic(
            "POST",
            reverse("stripe_webhook"),
            data=body,
            content_type="application/json",
        )
        self.assertEqual(missing.status_code, 400)
        forged = self.client.generic(
            "POST",
            reverse("stripe_webhook"),
            data=body,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="t=1,v1=deadbeef",
        )
        self.assertEqual(forged.status_code, 400)
        result.order.refresh_from_db()
        self.assertEqual(result.order.status, "pending_payment")

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_unit_test")
    def test_tampered_webhook_body_is_rejected(self):
        from shop.models import Product

        product = Product.objects.get(sku="SAMPLE-SB-1001")
        result = place_order(product, key="tampered-body")
        body, header = signed_event(result.order, "evt_tampered")
        changed = body.replace(b"evt_tampered", b"evt_changed!")
        response = self.client.generic(
            "POST",
            reverse("stripe_webhook"),
            data=changed,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=header,
        )
        self.assertEqual(response.status_code, 400)

    def test_protected_rows_cannot_be_deleted_by_application_code(self):
        with self.assertRaises(PermissionError):
            Payment.objects.all().delete()
        with self.assertRaises(PermissionError):
            AuditLog.objects.all().delete()
        with self.assertRaises(PermissionError):
            DataRights.objects.all().delete()
        with self.assertRaises(PermissionError):
            InventoryMovement.objects.all().delete()

    def test_security_headers(self):
        response = self.client.get(reverse("home"), secure=True)
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["X-Frame-Options"], "DENY")
        policy = response["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertIn("default-src 'self'", policy)
        self.assertIn("form-action 'self' https://checkout.stripe.com", policy)

    @override_settings(SECURE_HSTS_SECONDS=31536000, SECURE_HSTS_INCLUDE_SUBDOMAINS=True)
    def test_hsts_on_https(self):
        response = self.client.get(reverse("home"), secure=True)
        self.assertIn("max-age=31536000", response["Strict-Transport-Security"])

    def test_session_cookie_is_httponly(self):
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, "Lax")
        self.assertTrue(settings.CSRF_COOKIE_HTTPONLY)

    def test_secrets_are_not_in_the_repo(self):
        tracked = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).splitlines()
        self.assertNotIn(".env", tracked)
        patterns = (
            re.compile(r"sk_live_[A-Za-z0-9]"),
            re.compile(r"sk_test_[A-Za-z0-9]{16,}"),
            re.compile(r"whsec_[A-Za-z0-9]{16,}"),
            re.compile("rk_" + "live_[A-Za-z0-9]"),
        )
        skip = {".git", ".venv", "__pycache__", "staticfiles", "media"}
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [name for name in dirnames if name not in skip]
            for filename in filenames:
                if filename == ".env":
                    continue
                path = Path(dirpath) / filename
                text = path.read_text(errors="ignore")
                for pattern in patterns:
                    self.assertIsNone(pattern.search(text), f"{pattern.pattern} in {path}")

    def test_create_staff_command_sets_a_password_hash_and_totp_secret(self):
        call_command("create_staff", email="cmd@example.com", password="Warehouse-Filter-9")
        from shop.models import StaffUser

        user = StaffUser.objects.get(email="cmd@example.com")
        self.assertTrue(user.check_password("Warehouse-Filter-9"))
        self.assertNotIn("Warehouse-Filter-9", user.password)
        self.assertTrue(user.totp_secret)
        self.assertNotEqual(user.password, "Warehouse-Filter-9")


class EvidencePrivacyTests(TestCase):
    def test_shelf_notes_are_not_a_public_file_url(self):
        for path in ("/media/", "/media/evidence/sample.pdf", "/evidence/sample.pdf"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 404)
