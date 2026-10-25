import pyotp
from django.contrib.auth import authenticate, login, logout
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ..forms import LoginForm, ShipmentForm, TotpForm
from ..models import Order, ReferenceFilter, StaffUser
from ..services.checkout import CheckoutError
from ..services.shipping import mark_picking, record_shipment


def staff_login(request):
    if request.method == "GET":
        return render(request, "shop/staff/login.html", {"form": LoginForm()})
    form = LoginForm(request.POST)
    if not form.is_valid():
        return render(request, "shop/staff/login.html", {"form": form}, status=400)
    user = authenticate(
        request,
        username=form.cleaned_data["email"].lower(),
        password=form.cleaned_data["password"],
    )
    if user is None or not isinstance(user, StaffUser):
        return render(
            request,
            "shop/staff/login.html",
            {"form": form, "error": "The email or password was not accepted."},
            status=400,
        )
    request.session.cycle_key()
    request.session["staff_totp_user_id"] = user.id
    return redirect("staff_totp")


def staff_totp(request):
    user_id = request.session.get("staff_totp_user_id")
    if not user_id:
        return HttpResponseForbidden("Sign in with your password first.")
    user = StaffUser.objects.filter(pk=user_id, is_active=True).first()
    if user is None:
        return HttpResponseForbidden("Sign in with your password first.")
    form = TotpForm(request.POST or None)
    error = None
    if request.method == "POST" and form.is_valid():
        code = form.cleaned_data["code"].replace(" ", "")
        if pyotp.TOTP(user.totp_secret).verify(code, valid_window=1):
            login(request, user)
            request.session["staff_2fa"] = True
            request.session["actor"] = "staff"
            request.session.pop("staff_totp_user_id", None)
            return redirect("staff_orders")
        error = "That code was not accepted."
    return render(request, "shop/staff/totp.html", {"form": form, "error": error})


def staff_logout(request):
    if request.method != "POST":
        return HttpResponseForbidden("Sign out from the staff form.")
    refusal = _require_staff(request)
    if refusal is not None:
        return refusal
    logout(request)
    return redirect("staff_login")


def staff_orders(request):
    refusal = _require_staff(request)
    if refusal is not None:
        return refusal
    orders = Order.objects.order_by("-id")
    return render(request, "shop/staff/orders.html", {"orders": orders})


def staff_order(request, order_id):
    refusal = _require_staff(request)
    if refusal is not None:
        return refusal
    order = get_object_or_404(Order, pk=order_id)
    return render(
        request,
        "shop/staff/order_detail.html",
        {"order": order, "form": ShipmentForm()},
    )


@require_POST
def staff_pick(request, order_id):
    refusal = _require_staff(request)
    if refusal is not None:
        return refusal
    order = get_object_or_404(Order, pk=order_id)
    try:
        mark_picking(order=order, staff=request.user)
    except CheckoutError as exc:
        return render(request, "shop/message.html", {"message": exc.message}, status=400)
    return redirect("staff_order", order_id=order.id)


@require_POST
def staff_ship(request, order_id):
    refusal = _require_staff(request)
    if refusal is not None:
        return refusal
    order = get_object_or_404(Order, pk=order_id)
    form = ShipmentForm(request.POST)
    if not form.is_valid():
        return render(
            request,
            "shop/staff/order_detail.html",
            {"order": order, "form": form},
            status=400,
        )
    try:
        record_shipment(
            order=order,
            staff=request.user,
            carrier=form.cleaned_data["carrier"],
            tracking_number=form.cleaned_data["tracking_number"],
            service=form.cleaned_data["service"],
        )
    except CheckoutError as exc:
        return render(request, "shop/message.html", {"message": exc.message}, status=400)
    return redirect("staff_order", order_id=order.id)


def staff_catalog(request):
    refusal = _require_staff(request)
    if refusal is not None:
        return refusal
    records = ReferenceFilter.objects.select_related(
        "part_number__brand", "data_rights"
    ).order_by("status", "id")
    return render(request, "shop/staff/catalog.html", {"records": records})


def _require_staff(request):
    user = request.user
    if not user.is_authenticated or not request.session.get("staff_2fa") or not isinstance(user, StaffUser):
        return render(request, "shop/403.html", status=403)
    return None
