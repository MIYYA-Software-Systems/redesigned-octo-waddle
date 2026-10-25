from django.urls import path

from .views import public, staff

urlpatterns = [
    path("", public.home, name="home"),
    path("search/", public.search, name="search"),
    path("cart/", public.cart_detail, name="cart"),
    path("cart/add/", public.cart_add, name="cart_add"),
    path("cart/update/", public.cart_update, name="cart_update"),
    path("checkout/", public.checkout, name="checkout"),
    path(
        "checkout/return/<slug:public_number>/<str:token>/",
        public.checkout_return,
        name="checkout_return",
    ),
    path("orders/<slug:public_number>/<str:token>/", public.order_detail, name="order_detail"),
    path(
        "orders/<slug:public_number>/<str:token>/cancel/",
        public.order_cancel,
        name="order_cancel",
    ),
    path("stripe/webhook/", public.stripe_webhook, name="stripe_webhook"),
    path("staff/login/", staff.staff_login, name="staff_login"),
    path("staff/totp/", staff.staff_totp, name="staff_totp"),
    path("staff/logout/", staff.staff_logout, name="staff_logout"),
    path("staff/orders/", staff.staff_orders, name="staff_orders"),
    path("staff/orders/<int:order_id>/", staff.staff_order, name="staff_order"),
    path("staff/orders/<int:order_id>/pick/", staff.staff_pick, name="staff_pick"),
    path("staff/orders/<int:order_id>/ship/", staff.staff_ship, name="staff_ship"),
    path("staff/catalog/", staff.staff_catalog, name="staff_catalog"),
]
