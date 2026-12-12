"""Authenticators: callables taking (request) and returning a user or None.

The default, ``session``, uses Django's session (``request.user``) and
applies CSRF checks to writes, as the rest of your site does. Add your own
for bearer tokens, e.g. with Django REST framework's tokens::

    def drf_token(request):
        from rest_framework.authentication import TokenAuthentication
        result = TokenAuthentication().authenticate(request)
        return result[0] if result else None

    HIBIRA = {"CHAT": {"AUTHENTICATORS": ["myapp.chat.drf_token",
                                          "django_hibira.chat.auth.session"]}}

A token authenticator needs no CSRF check: browsers don't attach bearer
tokens by themselves.
"""

from __future__ import annotations

from typing import Any

from django.middleware.csrf import CsrfViewMiddleware

from .errors import ChatError

SAFE = {"GET", "HEAD", "OPTIONS"}


class _Csrf(CsrfViewMiddleware):
    def _reject(self, request: Any, reason: str) -> Any:
        return reason


def session(request: Any) -> Any:
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None
    if request.method not in SAFE:
        check = _Csrf(lambda r: None)
        check.process_request(request)
        reason = check.process_view(request, None, (), {})
        if reason is not None:
            raise ChatError("forbidden", "CSRF check failed. Send the X-CSRFToken header.")
    return user


def authenticate(request: Any) -> Any:
    from .conf import get_chat_settings

    for authenticator in get_chat_settings().authenticators:
        user = authenticator(request)
        if user is not None:
            return user
    return None
