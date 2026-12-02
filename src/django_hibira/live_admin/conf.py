"""Settings for the live admin, in ``HIBIRA["ADMIN"]``::

    HIBIRA = {
        "ADMIN": {
            "LOCKS": False,             # no edit locks
            "EXCLUDE": ["auth.user"],   # no live lists or records for these
        },
    }
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string

from ..conf import get_settings

DEFAULTS: dict[str, Any] = {
    # A count of who has the admin open, next to the user menu.
    "ONLINE": True,
    # Avatars of everyone else on the same page.
    "PRESENCE": True,
    # One person edits a record at a time; the others see who.
    "LOCKS": True,
    # Change lists refresh when rows are saved or deleted.
    "LIVE_LISTS": True,
    # A change form says so when someone else saves the record.
    "LIVE_RECORDS": True,
    # Toasts sent with django_hibira.live_admin.notify().
    "NOTIFICATIONS": True,
    # Models (app_label.model_name) left out of live lists and records.
    "EXCLUDE": [],
    # Callable or dotted path taking (request): may this user use the live
    # admin? Defaults to is_active and is_staff, as AdminSite does.
    "PERMISSION": None,
    # Callable or dotted path taking (user), returning {"name": ...,
    # "avatar": url or None}. Defaults to the full name or username.
    "USER_INFO": None,
}


@dataclass(frozen=True)
class AdminSettings:
    online: bool
    presence: bool
    locks: bool
    live_lists: bool
    live_records: bool
    notifications: bool
    exclude: frozenset[str]
    permission: Callable[..., Any] | None
    user_info: Callable[..., Any] | None


def _callable(value: Any) -> Callable[..., Any] | None:
    if value is None or callable(value):
        return value
    return import_string(value)


def get_admin_settings() -> AdminSettings:
    user = get_settings().admin or {}
    unknown = set(user) - set(DEFAULTS)
    if unknown:
        raise ImproperlyConfigured(f'Unknown HIBIRA["ADMIN"] setting(s): {", ".join(sorted(unknown))}')
    v = {**DEFAULTS, **user}
    return AdminSettings(
        online=bool(v["ONLINE"]),
        presence=bool(v["PRESENCE"]),
        locks=bool(v["LOCKS"]),
        live_lists=bool(v["LIVE_LISTS"]),
        live_records=bool(v["LIVE_RECORDS"]),
        notifications=bool(v["NOTIFICATIONS"]),
        exclude=frozenset(str(m).lower() for m in v["EXCLUDE"] or ()),
        permission=_callable(v["PERMISSION"]),
        user_info=_callable(v["USER_INFO"]),
    )
