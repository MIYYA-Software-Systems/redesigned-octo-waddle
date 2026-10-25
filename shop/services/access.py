import hashlib
import hmac

from django.http import Http404

from ..models import Order

_DUMMY_HASH = hashlib.sha256(b"missing-order").hexdigest()


def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def fetch_order(public_number, token):
    """The public order number is not a secret. The token is."""
    digest = hash_token(token or "")
    order = Order.objects.filter(public_number=public_number).first()
    expected = order.access_token_hash if order is not None else _DUMMY_HASH
    if not hmac.compare_digest(digest, expected) or order is None:
        raise Http404()
    return order
