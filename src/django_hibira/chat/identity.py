"""Who the chat's users are: your own user model, seen through two hooks.

``IDENTITY`` maps a user object to ``{"id", "name", "avatar_url"}`` and
``USERS`` looks up user IDs (for names, and to refuse IDs that are not
users). Replace either in ``HIBIRA["CHAT"]`` when your users need it, for
example to scope ``USERS`` to the requester's organisation.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError


def _name(user: Any) -> str:
    full = ""
    get_full_name = getattr(user, "get_full_name", None)
    if callable(get_full_name):
        full = (get_full_name() or "").strip()
    if not full:
        full = str(getattr(user, "name", "") or "").strip()
    if not full:
        get_username = getattr(user, "get_username", None)
        full = str(get_username() if callable(get_username) else user.pk)
    return full


def default_identity(user: Any) -> dict[str, Any]:
    return {"id": str(user.pk), "name": _name(user), "avatar_url": None}


def default_users(ids: list[str], request: Any = None) -> dict[str, dict[str, Any]]:
    model = get_user_model()
    pk = model._meta.pk
    keys = []
    for value in ids:
        try:
            keys.append(pk.to_python(value))
        except (ValidationError, ValueError, TypeError):
            continue
    if not keys:
        return {}
    from .conf import get_chat_settings

    identity = get_chat_settings().identity
    found = {}
    for user in model._default_manager.filter(pk__in=keys, is_active=True) if hasattr(model, "is_active") else model._default_manager.filter(pk__in=keys):
        item = identity(user)
        found[str(item["id"])] = item
    return found
