from datetime import timedelta

from django.http import HttpResponse
from django.utils import timezone


SEARCH_LIMIT = 120
LOGIN_LIMIT = 20
CHECKOUT_LIMIT = 40
WINDOW = timedelta(minutes=1)


class SecurityHeadersMiddleware:
    """Headers from the architecture's security list that Django does not set itself."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["Content-Security-Policy"] = (
            "default-src 'self'; "
            "img-src 'self'; "
            "style-src 'self'; "
            "script-src 'self'; "
            "font-src 'self'; "
            "form-action 'self' https://checkout.stripe.com; "
            "frame-ancestors 'none'; "
            "base-uri 'self'"
        )
        response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response


class RateLimitMiddleware:
    """Cap repeats of search, staff login, and checkout from one address."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        action, limit = self._rule(request)
        if action is not None and not _allow(action, _client_ip(request), limit):
            return HttpResponse(
                "Too many requests. Wait a minute and try again.",
                status=429,
                content_type="text/plain",
            )
        return self.get_response(request)

    def _rule(self, request):
        if request.path == "/search/" and request.method == "GET" and request.GET.get("q"):
            return "search", SEARCH_LIMIT
        if request.path == "/staff/login/" and request.method == "POST":
            return "login", LOGIN_LIMIT
        if request.path == "/checkout/" and request.method == "POST":
            return "checkout", CHECKOUT_LIMIT
        return None, None


def _client_ip(request):
    return (request.META.get("REMOTE_ADDR") or "unknown")[:64]


def _allow(action, ip, limit):
    from .models import RateLimit

    now = timezone.now()
    bucket, _created = RateLimit.objects.get_or_create(
        action=action,
        ip=ip,
        defaults={"window_start": now, "hits": 0},
    )
    if now - bucket.window_start >= WINDOW:
        bucket.window_start = now
        bucket.hits = 0
    bucket.hits += 1
    bucket.save(update_fields=["window_start", "hits"])
    return bucket.hits <= limit
