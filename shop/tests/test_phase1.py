import threading
from datetime import timedelta

from django.core import mail
from django.core.management import call_command
from django.db import close_old_connections, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from shop.models import InventoryBalance, InventoryMovement, Job, Order, OrderLine, Shipment
from shop.sample_data import load_sample_data
from shop.services.inventory import release_expired_holds
from shop.tests.support import login_staff, make_priced_product, place_order, ship_to, signed_event
from shop.services.checkout import start_checkout


@override_settings(STRIPE_SECRET_KEY="", STRIPE_WEBHOOK_SECRET="")
class SearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        load_sample_data()

    def test_stocked_number_shows_the_record_and_the_buy_button(self):
        response = self.client.get(reverse("search"), {"q": "sb 1001"})
        self.assertContains(response, "Samplebox Filters")
        self.assertContains(response, "SB-1001")
        self.assertContains(response, "Add to cart")
        self.assertContains(response, "read from our shelf sample")
        self.assertContains(response, "$24.95")
        self.assertContains(response, "No verified equivalent.")
        self.assertContains(response, "We sell this number.")
        self.assertNotContains(response, "may be equivalent")
        self.assertNotContains(response, "listed as an equivalent")

    def test_unlicensed_starter_number_says_not_on_file(self):
        response = self.client.get(reverse("search"), {"q": "ZZ-NOT-ON-FILE"})
        self.assertContains(response, "Not on file")
        self.assertNotContains(response, "Add to cart")
        self.assertNotContains(response, "micron")
        self.assertNotContains(response, "Baldwin")
        self.assertNotContains(response, "Donaldson")
        self.assertNotContains(response, "Fleetguard")
        self.assertNotContains(response, "Oil Filter")
        branded = self.client.get(reverse("search"), {"q": "SB-1001", "brand": "Baldwin"})
        self.assertContains(branded, "Not on file")
        self.assertNotContains(branded, "Add to cart")
        self.assertNotContains(branded, "This is Baldwin")

    def test_published_unstocked_number_has_no_cart_and_names_no_other_brand(self):
        response = self.client.get(reverse("search"), {"q": "SB-2204"})
        self.assertContains(response, "Samplebox Filters")
        self.assertContains(response, "SB-2204")
        self.assertContains(response, "We do not stock this number.")
        self.assertNotContains(response, "Add to cart")
        self.assertNotContains(response, "Fleetguard")
        self.assertNotContains(response, "Donaldson")
        self.assertNotContains(response, "Baldwin")
        self.assertNotContains(response, "listed as an equivalent")

    def test_draft_record_is_invisible_and_no_equivalent_is_claimed(self):
        response = self.client.get(reverse("search"), {"q": "SB-DRAFT"})
        self.assertContains(response, "Not on file")
        self.assertNotContains(response, "draft-only spec text")
        self.assertNotContains(response, "equivalent")
        from shop.models import DataRights

        rights = DataRights.objects.get(adapter_name="shelf_sample")
        rights.allows_interchange = True
        rights.save(update_fields=["allows_interchange"])
        stocked = self.client.get(reverse("search"), {"q": "SB-1001"})
        self.assertContains(stocked, "No verified equivalent.")
        self.assertNotContains(stocked, "listed as an equivalent")
        self.assertNotContains(stocked, "may be equivalent")


@override_settings(STRIPE_SECRET_KEY="", STRIPE_WEBHOOK_SECRET="")
class CheckoutTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        load_sample_data()

    def _product(self):
        from shop.models import Product

        return Product.objects.get(sku="SAMPLE-SB-1001")

    def _post_checkout(self, extra=None):
        product = self._product()
        self.client.post(reverse("cart_add"), {"product_id": product.id, "qty": 1})
        self.client.get(reverse("checkout"))
        key = self.client.session["checkout_idempotency_key"]
        data = {
            "idempotency_key": key,
            "email": "buyer@example.com",
            "name": "Buyer Example",
            "phone": "",
            "line1": "1 Sample Street",
            "line2": "",
            "city": "Town",
            "region": "TX",
            "postal_code": "73301",
        }
        if extra:
            data.update(extra)
        return key, self.client.post(reverse("checkout"), data)

    def test_missing_stripe_keys_save_the_order_and_explain(self):
        _key, response = self._post_checkout({"unit_price_cents": "1", "total_cents": "1"})
        self.assertEqual(response.status_code, 302)
        followed = self.client.get(response["Location"])
        self.assertContains(followed, "Card checkout is not configured")
        self.assertContains(followed, "Nothing was charged")
        order = Order.objects.get()
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertIsNone(order.stripe_checkout_session_id)
        line = order.lines.get()
        self.assertEqual(line.unit_price_cents, 2495)
        self.assertEqual(order.total_cents, 2495)

    @override_settings(STRIPE_SECRET_KEY="sk_test_placeholder", STRIPE_WEBHOOK_SECRET="whsec_unit_test")
    def test_second_click_creates_one_order_and_one_stripe_session(self):
        from unittest.mock import patch

        fake = type("Session", (), {})()
        fake.id = "cs_test_one"
        fake.url = "https://checkout.stripe.com/c/pay/cs_test_one"
        with patch("stripe.checkout.Session.create", return_value=fake) as created:
            key, first = self._post_checkout({"unit_price_cents": "1"})
            second = self.client.post(
                reverse("checkout"),
                {
                    "idempotency_key": key,
                    "email": "buyer@example.com",
                    "name": "Buyer Example",
                    "phone": "",
                    "line1": "1 Sample Street",
                    "line2": "",
                    "city": "Town",
                    "region": "TX",
                    "postal_code": "73301",
                    "unit_price_cents": "1",
                },
            )
        self.assertEqual(first.status_code, 302)
        self.assertIn("checkout.stripe.com", first["Location"])
        self.assertEqual(second.status_code, 302)
        self.assertEqual(created.call_count, 1)
        self.assertEqual(Order.objects.count(), 1)
        order = Order.objects.get()
        self.assertEqual(order.stripe_checkout_session_id, "cs_test_one")
        self.assertEqual(order.lines.get().unit_price_cents, 2495)

    def test_hold_expiry_returns_stock(self):
        product = self._product()
        balance = InventoryBalance.objects.get(product=product)
        result = place_order(product, key="hold-expiry")
        reservation = result.order.reservations.get()
        reservation.expires_at = timezone.now() - timedelta(minutes=1)
        reservation.save(update_fields=["expires_at"])
        release_expired_holds()
        balance.refresh_from_db()
        reservation.refresh_from_db()
        self.assertEqual(balance.qty_on_hand, 8)
        self.assertEqual(balance.qty_reserved, 0)
        self.assertEqual(reservation.status, "released")

    def test_success_redirect_does_not_mark_the_order_paid(self):
        result = place_order(self._product(), key="success-redirect")
        url = reverse("checkout_return", args=[result.order.public_number, result.token])
        response = self.client.get(url)
        self.assertContains(response, "Confirming payment")
        self.assertContains(response, "does not mark the order paid")
        result.order.refresh_from_db()
        self.assertEqual(result.order.status, Order.Status.PENDING_PAYMENT)
        self.client.get(url + "?status=paid&paid=1")
        result.order.refresh_from_db()
        self.assertEqual(result.order.status, Order.Status.PENDING_PAYMENT)

    def test_order_link_does_not_open_another_order(self):
        product = self._product()
        first = place_order(product, key="link-a", email="a@example.com")
        second = place_order(product, key="link-b", email="b@example.com")
        swapped = reverse("order_detail", args=[second.order.public_number, first.token])
        self.assertEqual(self.client.get(swapped).status_code, 404)
        wrong = reverse("order_detail", args=[first.order.public_number, "not-the-token"])
        self.assertEqual(self.client.get(wrong).status_code, 404)
        own = reverse("order_detail", args=[first.order.public_number, first.token])
        opened = self.client.get(own)
        self.assertEqual(opened.status_code, 200)
        self.assertContains(opened, first.order.public_number)
        self.assertNotContains(opened, second.order.public_number)
        self.assertEqual(self.client.get(f"/orders/{first.order.public_number}/").status_code, 404)

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_unit_test")
    def test_duplicate_webhook_reduces_stock_once_and_emails_once(self):
        product = self._product()
        result = place_order(product, key="webhook-once")
        body, header = signed_event(result.order, "evt_paid_once")
        first = self.client.generic(
            "POST",
            reverse("stripe_webhook"),
            data=body,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=header,
        )
        second = self.client.generic(
            "POST",
            reverse("stripe_webhook"),
            data=body,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=header,
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        other_body, other_header = signed_event(result.order, "evt_paid_again")
        third = self.client.generic(
            "POST",
            reverse("stripe_webhook"),
            data=other_body,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=other_header,
        )
        self.assertEqual(third.status_code, 200)
        call_command("work_jobs")
        call_command("work_jobs")
        result.order.refresh_from_db()
        balance = InventoryBalance.objects.get(product=product)
        self.assertEqual(result.order.status, Order.Status.PAID)
        self.assertEqual(balance.qty_on_hand, 7)
        self.assertEqual(balance.qty_reserved, 0)
        self.assertEqual(InventoryMovement.objects.filter(order=result.order, reason="commit").count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(result.order.public_number, mail.outbox[0].body)
        self.assertEqual(
            Job.objects.filter(kind="send_order_confirmation", done_at__isnull=False).count(),
            1,
        )

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_unit_test")
    def test_amount_mismatch_needs_review_and_does_not_ship(self):
        product = self._product()
        result = place_order(product, key="amount-mismatch")
        before = InventoryBalance.objects.get(product=product).qty_on_hand
        body, header = signed_event(result.order, "evt_wrong_amount", amount_cents=result.order.total_cents + 100)
        response = self.client.generic(
            "POST",
            reverse("stripe_webhook"),
            data=body,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=header,
        )
        self.assertEqual(response.status_code, 200)
        result.order.refresh_from_db()
        balance = InventoryBalance.objects.get(product=product)
        self.assertEqual(result.order.status, Order.Status.PAID_NEEDS_REVIEW)
        self.assertEqual(balance.qty_on_hand, before)
        self.assertEqual(balance.qty_reserved, 1)
        self.assertFalse(Shipment.objects.filter(order=result.order).exists())
        login_staff(self.client)
        shipped = self.client.post(
            reverse("staff_ship", args=[result.order.id]),
            {"carrier": "Example Carrier", "service": "", "tracking_number": "TRACK-1"},
        )
        self.assertEqual(shipped.status_code, 400)
        self.assertFalse(Shipment.objects.filter(order=result.order).exists())


@override_settings(STRIPE_SECRET_KEY="", STRIPE_WEBHOOK_SECRET="")
class LastUnitTests(TransactionTestCase):
    def setUp(self):
        load_sample_data()
        self.product = make_priced_product(
            sku="SAMPLE-LAST-1",
            raw_number="SB-LAST",
            price_cents=1000,
            stock=1,
            name="Samplebox last unit (sample data)",
        )

    def test_two_checkouts_cannot_buy_the_last_unit_twice(self):
        barrier = threading.Barrier(2)
        results = []
        errors = []
        product_id = self.product.id

        def attempt(key):
            try:
                close_old_connections()
                barrier.wait(timeout=5)
                from shop.models import Product

                product = Product.objects.get(pk=product_id)
                start_checkout(
                    idempotency_key=key,
                    ship_to=ship_to(email=f"{key}@example.com"),
                    lines=[{"product": product, "qty": 1}],
                )
                results.append("ok")
            except Exception as exc:
                from shop.services.checkout import JustSold

                if isinstance(exc, JustSold):
                    results.append("sold")
                else:
                    errors.append(repr(exc))
            finally:
                connections.close_all()

        first = threading.Thread(target=attempt, args=("last-unit-a",))
        second = threading.Thread(target=attempt, args=("last-unit-b",))
        first.start()
        second.start()
        first.join(10)
        second.join(10)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(errors, [])
        self.assertCountEqual(results, ["ok", "sold"])
        self.assertEqual(Order.objects.count(), 1)
        balance = InventoryBalance.objects.get(product_id=product_id)
        self.assertEqual(balance.qty_on_hand, 1)
        self.assertEqual(balance.qty_reserved, 1)
        self.assertEqual(OrderLine.objects.count(), 1)
