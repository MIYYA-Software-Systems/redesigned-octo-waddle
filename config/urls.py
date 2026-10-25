from django.urls import include, path

urlpatterns = [
    path("", include("shop.urls")),
]

handler404 = "shop.views.public.page_not_found"
handler500 = "shop.views.public.server_error"
