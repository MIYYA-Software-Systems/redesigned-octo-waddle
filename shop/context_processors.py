from django.conf import settings


def shop_wide(request):
    count = 0
    cart_id = request.session.get("cart_count")
    if isinstance(cart_id, int):
        count = cart_id
    return {
        "cart_count": count,
        "contact_email": settings.SHOP_CONTACT_EMAIL,
    }
