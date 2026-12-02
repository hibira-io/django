"""Channel names the live admin uses, and who may join them.

- ``presence-hibira-admin-online``: everyone with the admin open.
- ``presence-hibira-admin-page-<digest>``: everyone on one admin page.
- ``presence-hibira-admin-record-<app>.<model>.<digest>``: everyone on one
  record's change form. The member who joined first holds the edit lock.
- ``private-hibira-admin-list-<app>.<model>``: told when rows change.
- ``private-hibira-admin-user-<pk>``: one user's notifications.
"""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any

from django.apps import apps
from django.core import signing
from django.http import HttpRequest

from .conf import get_admin_settings

PREFIX = "hibira-admin-"
ONLINE = "presence-hibira-admin-online"
# A lock holder keeps their place across reconnects for this long.
MAX_SINCE_AGE_MS = 12 * 60 * 60 * 1000

_RECORD = re.compile(r"^presence-hibira-admin-record-([a-z0-9_]+)\.([a-z0-9_]+)\.[0-9a-f]{24}$")
_LIST = re.compile(r"^private-hibira-admin-list-([a-z0-9_]+)\.([a-z0-9_]+)$")
_PAGE = re.compile(r"^presence-hibira-admin-page-[0-9a-f]{24}$")
_USER = re.compile(r"^private-hibira-admin-user-(.+)$")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def page_channel(path: str) -> str:
    return f"presence-hibira-admin-page-{_digest(path)}"


def record_channel(model: Any, pk: Any) -> str:
    opts = model._meta
    return f"presence-hibira-admin-record-{opts.app_label}.{opts.model_name}.{_digest(f'{opts.label_lower}:{pk}')}"


def list_channel(model: Any) -> str:
    opts = model._meta
    return f"private-hibira-admin-list-{opts.app_label}.{opts.model_name}"


def user_channel(user_or_pk: Any) -> str:
    pk = getattr(user_or_pk, "pk", user_or_pk)
    return f"private-hibira-admin-user-{pk}"


def can_use(request: HttpRequest) -> bool:
    """May this request's user use the live admin at all?"""
    check = get_admin_settings().permission
    if check is not None:
        return bool(check(request))
    user = getattr(request, "user", None)
    return bool(user is not None and user.is_active and user.is_staff)


def member_info(user: Any) -> dict[str, Any]:
    """What other admin users see about this one."""
    custom = get_admin_settings().user_info
    info: dict[str, Any] = dict(custom(user)) if custom else {}
    name = str(info.get("name") or _name(user))
    return {"name": name, "initials": _initials(name), "avatar": info.get("avatar") or None}


def authorize(request: HttpRequest, channel: str) -> dict[str, Any] | bool:
    """Called by POST /hibira/auth for every hibira-admin- channel."""
    if not can_use(request):
        return False
    user = request.user
    s = get_admin_settings()

    if channel.startswith("private-"):
        m = _LIST.match(channel)
        if m:
            return (s.live_lists or s.live_records) and _may_view(user, m.group(1), m.group(2))
        m = _USER.match(channel)
        if m:
            return s.notifications and m.group(1) == str(user.pk)
        return False

    info: dict[str, Any] = {**member_info(user), "since": _since(request)}
    if channel == ONLINE:
        allowed = s.online
    elif _PAGE.match(channel):
        allowed = s.presence
    else:
        m = _RECORD.match(channel)
        allowed = bool(m) and (s.presence or s.locks) and _may_view(user, m.group(1), m.group(2))
        if allowed:
            # View-only users are shown but never hold the edit lock.
            info["edit"] = _may_change(user, m.group(1), m.group(2))
    if not allowed:
        return False
    return {"user_id": str(user.pk), "user_info": info}


def _may_view(user: Any, app_label: str, model_name: str) -> bool:
    return _has(user, app_label, model_name, "view") or _has(user, app_label, model_name, "change")


def _may_change(user: Any, app_label: str, model_name: str) -> bool:
    return _has(user, app_label, model_name, "change")


def _has(user: Any, app_label: str, model_name: str, action: str) -> bool:
    try:
        model = apps.get_model(app_label, model_name)
    except LookupError:
        return False
    opts = model._meta
    return user.has_perm(f"{opts.app_label}.{action}_{opts.model_name}")


def _since(request: HttpRequest) -> int:
    """When this page was rendered, in ms. The record's earliest member holds
    its lock; the page's own time (signed by the server, rather than the time
    of this auth) keeps a holder's place when their connection drops for a
    moment and can't be made up by the browser."""
    from .middleware import SINCE_SALT

    now = int(time.time() * 1000)
    try:
        value = int(signing.TimestampSigner(salt=SINCE_SALT).unsign(
            request.POST.get("since", ""), max_age=MAX_SINCE_AGE_MS / 1000
        ))
    except (signing.BadSignature, ValueError):
        return now
    return min(value, now)


def _name(user: Any) -> str:
    full = user.get_full_name() if hasattr(user, "get_full_name") else ""
    return (full or "").strip() or user.get_username()


def _initials(name: str) -> str:
    parts = [p for p in re.split(r"[\s._@-]+", name) if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper() if parts[0].isascii() else parts[0][:1]
    return (parts[0][:1] + parts[-1][:1]).upper()
