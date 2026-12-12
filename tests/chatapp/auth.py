"""Test-only bearer tokens: "Bearer test-<username>". Never use in production."""

from django.contrib.auth import get_user_model

TENANTS = {"tina": "t2"}


def bearer(request):
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer test-"):
        return None
    username = header[len("Bearer test-"):]
    return get_user_model().objects.filter(username=username).first()


def tenant(request):
    header = request.headers.get("Authorization", "")
    username = header[len("Bearer test-"):] if header.startswith("Bearer test-") else getattr(getattr(request, "user", None), "username", "")
    return TENANTS.get(username)
