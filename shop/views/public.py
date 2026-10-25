import uuid

from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from ..forms import CartQtyForm, CheckoutForm
from ..models import Brand, Cart, CartLine, Product, ShopSetting
from ..services.catalog import NotForSale, available_qty, open_price_cents, require_sellable
from ..services.checkout import CheckoutError, JustSold, ShipTo, cancel_pending_order, start_checkout
from ..services.normalize import normalize_part_number
from ..services.access import fetch_order
from ..services.payments import InvalidSignature, WebhookProcessingError, apply_webhook
from ..services.search import search_numbers


def home(request):
    return render(request, "shop/home.html")


def search(request):
    raw_query = (request.GET.get("q") or "").strip()[:80]
    brand_text = (request.GET.get("brand") or "").strip()[:80]
    brand = None
    unknown_brand = False
    if brand_text:
        brand = Brand.objects.filter(slug__iexact=brand_text).first()
        if brand is None:
            brand = Brand.objects.filter(name__iexact=brand_text).first()
        if brand is None:
            unknown_brand = True
    if unknown_brand or not raw_query:
        outcome = {"normalized": normalize_part_number(raw_query), "stored": [], "live": []}
    else:
        outcome = search_numbers(raw_query, brand=brand)
    not_on_file = bool(raw_query) and not outcome["stored"] and not outcome["live"]
    return render(
        request,
        "shop/search.html",
        {
            "query": raw_query,
            "brand_text": brand_text,
            "not_on_file": not_on_file,
            "stored": outcome["stored"],
            "live": outcome["live"],
            "asked": bool(raw_query),
        },
    )


def cart_detail(request):
    cart = _cart(request)
    rows = [_cart_row(line) for line in cart.lines.select_related("product")]
    goods = sum(row["line_cents"] for row in rows if row["line_cents"] is not None)
    return render(
        request,
        "shop/cart.html",
        {"rows": rows, "goods_cents": goods, "quote_ready": all(row["for_sale"] for row in rows) and bool(rows)},
    )


@require_POST
def cart_add(request):
    product = get_object_or_404(Product, pk=request.POST.get("product_id") or 0)
    try:
        qty = int(request.POST.get("qty") or 1)
    except ValueError:
        qty = 1
    if qty < 1 or qty > 99:
        qty = 1
    try:
        require_sellable(product)
    except NotForSale:
        return render(request, "shop/message.html", {"message": "That part is not for sale."}, status=400)
    cart = _cart(request)
    line, created = CartLine.objects.get_or_create(cart=cart, product=product, defaults={"qty": qty})
    if not created:
        line.qty = min(99, line.qty + qty)
        line.save(update_fields=["qty"])
    _remember_count(request, cart)
    return redirect("cart")


@require_POST
def cart_update(request):
    form = CartQtyForm(request.POST)
    if not form.is_valid():
        return redirect("cart")
    cart = _cart(request)
    line = CartLine.objects.filter(cart=cart, pk=form.cleaned_data["line_id"]).first()
    if line is None:
        return redirect("cart")
    qty = form.cleaned_data["qty"]
    if qty == 0:
        line.delete()
    else:
        line.qty = qty
        line.save(update_fields=["qty"])
    _remember_count(request, cart)
    return redirect("cart")


def checkout(request):
    cart = _cart(request)
    lines = list(cart.lines.select_related("product", "product__primary_part_number"))
    rows = [_cart_row(line) for line in lines]
    quote = _quote(rows)
    if request.method == "GET":
        if "checkout_idempotency_key" not in request.session:
            request.session["checkout_idempotency_key"] = str(uuid.uuid4())
        form = CheckoutForm(initial={"idempotency_key": request.session["checkout_idempotency_key"]})
        return render(
            request,
            "shop/checkout.html",
            {"form": form, "rows": rows, "blocked": not rows, "quote": quote},
        )

    form = CheckoutForm(request.POST)
    if not form.is_valid():
        return render(
            request,
            "shop/checkout.html",
            {"form": form, "rows": rows, "blocked": False, "quote": quote},
            status=400,
        )

    # Prices and quantities come from the database and the cart. Posted prices are ignored.
    ship = ShipTo(
        email=form.cleaned_data["email"],
        name=form.cleaned_data["name"],
        phone=form.cleaned_data["phone"],
        line1=form.cleaned_data["line1"],
        line2=form.cleaned_data["line2"],
        city=form.cleaned_data["city"],
        region=form.cleaned_data["region"],
        postal_code=form.cleaned_data["postal_code"],
    )
    try:
        result = start_checkout(
            idempotency_key=form.cleaned_data["idempotency_key"],
            ship_to=ship,
            lines=[{"product": line.product, "qty": line.qty} for line in lines],
            remembered_payment_url=_remembered_url(request),
        )
    except JustSold as exc:
        return render(
            request,
            "shop/checkout.html",
            {"form": form, "rows": rows, "blocked": False, "quote": quote, "error": exc.message},
            status=409,
        )
    except CheckoutError as exc:
        return render(
            request,
            "shop/checkout.html",
            {"form": form, "rows": rows, "blocked": False, "quote": quote, "error": exc.message},
            status=400,
        )

    if result.created:
        cart.lines.all().delete()
        _remember_count(request, cart)
        request.session.pop("checkout_idempotency_key", None)
    if result.token:
        request.session["order_token"] = result.token
        request.session["order_public_number"] = result.order.public_number
    if result.payment_url:
        urls = request.session.get("stripe_checkout_urls", {})
        urls[str(result.order.id)] = result.payment_url
        request.session["stripe_checkout_urls"] = urls
        return redirect(result.payment_url)

    if result.configuration_message:
        request.session["checkout_notice"] = result.configuration_message
    token = result.token or request.session.get("order_token")
    if token and result.order.public_number:
        return redirect("order_detail", public_number=result.order.public_number, token=token)
    return render(
        request,
        "shop/message.html",
        {"message": result.configuration_message or "Your order is saved."},
    )


def checkout_return(request, public_number, token):
    """Stripe's browser redirect. This never marks an order paid."""
    order = fetch_order(public_number, token)
    return render(
        request,
        "shop/checkout_return.html",
        {"order": order, "cancelled": request.GET.get("cancelled") == "1"},
    )


def order_detail(request, public_number, token):
    order = fetch_order(public_number, token)
    notice = request.session.pop("checkout_notice", "")
    return render(request, "shop/order_detail.html", {"order": order, "notice": notice})


@require_POST
def order_cancel(request, public_number, token):
    order = fetch_order(public_number, token)
    try:
        cancel_pending_order(order)
    except CheckoutError as exc:
        return render(request, "shop/message.html", {"message": exc.message}, status=400)
    return redirect("order_detail", public_number=public_number, token=token)


@csrf_exempt
@require_POST
def stripe_webhook(request):
    signature = request.META.get("HTTP_STRIPE_SIGNATURE", "")
    try:
        apply_webhook(request.body, signature)
    except InvalidSignature:
        return HttpResponse("Rejected.", status=400, content_type="text/plain")
    except WebhookProcessingError:
        return HttpResponse("Not processed.", status=500, content_type="text/plain")
    return HttpResponse("OK", status=200, content_type="text/plain")


def page_not_found(request, exception):
    return render(request, "shop/404.html", status=404)


def server_error(request):
    return render(request, "shop/500.html", status=500)


def _cart(request):
    if not request.session.session_key:
        request.session.save()
    if not request.session.get("staff_2fa"):
        request.session["actor"] = "customer"
    cart, _created = Cart.objects.get_or_create(session_key=request.session.session_key)
    return cart


def _remember_count(request, cart):
    total = cart.lines.aggregate(total=Sum("qty"))["total"] or 0
    request.session["cart_count"] = total


def _remembered_url(request):
    public = request.session.get("order_public_number")
    if not public:
        return None
    from ..models import Order

    order = Order.objects.filter(public_number=public).first()
    if order is None:
        return None
    return request.session.get("stripe_checkout_urls", {}).get(str(order.id))


def _quote(rows):
    shop = ShopSetting.objects.filter(pk=1).first()
    shipping = shop.shipping_cents if shop else 0
    tax = shop.tax_cents if shop else 0
    goods = sum(row["line_cents"] for row in rows if row["line_cents"] is not None)
    ready = bool(rows) and all(row["for_sale"] for row in rows)
    return {
        "goods_cents": goods,
        "shipping_cents": shipping,
        "tax_cents": tax,
        "total_cents": goods + shipping + tax if ready else None,
        "ready": ready,
    }


def _cart_row(line):
    product = line.product
    try:
        require_sellable(product)
        unit = open_price_cents(product)
        for_sale = True
    except NotForSale:
        unit = None
        for_sale = False
    return {
        "line": line,
        "product": product,
        "qty": line.qty,
        "unit_cents": unit,
        "line_cents": None if unit is None else unit * line.qty,
        "for_sale": for_sale,
        "available": available_qty(product),
    }
