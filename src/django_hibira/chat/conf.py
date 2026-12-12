"""Settings for customer-managed chat, in ``HIBIRA["CHAT"]``::

    HIBIRA = {
        "CHAT": {
            "TENANT": "myapp.chat.tenant",        # optional tenant scope
            "POLICY": "myapp.chat.allow",         # optional extra checks
            "PUBLISH": "on_commit",               # or "worker"
        },
    }

Messages, conversations and members live in your database. Hibira only
carries hints (``seq``, ``rev``, user IDs) on private channels.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.conf import settings as django_settings
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string

DEFAULTS: dict[str, Any] = {
    # Prefix of the chat tables. Read by the models and the migrations, so
    # set it before the first migrate and leave it.
    "TABLE_PREFIX": "chat_",
    # Callables (or dotted paths) taking (request) and returning the signed-in
    # user or None, tried in order. The default uses Django's session (with
    # CSRF checks on writes, like the rest of your site).
    "AUTHENTICATORS": ["django_hibira.chat.auth.session"],
    # (user) -> {"id": str, "name": str, "avatar_url": str | None}.
    "IDENTITY": "django_hibira.chat.identity.default_identity",
    # (ids: list[str], request) -> {id: {"id", "name", "avatar_url"}} for the
    # IDs that are real users the requester may chat with. Used for names and
    # to refuse unknown member IDs.
    "USERS": "django_hibira.chat.identity.default_users",
    # (request) -> tenant ID or None. When set, every query is scoped by it.
    "TENANT": None,
    # (request, action, conversation, message) -> bool. False refuses with
    # 403. Actions: create, view, send, edit, delete, react, read, update,
    # manage_members, upload, download.
    "POLICY": None,
    # "on_commit": publish hints right after the transaction commits (the
    # outbox worker retries what failed). "worker": only the worker publishes.
    "PUBLISH": "on_commit",
    # Outbox worker.
    "OUTBOX_LEASE_SECONDS": 30,
    "OUTBOX_MAX_ATTEMPTS": 12,
    "OUTBOX_BACKOFF_BASE": 1.0,
    "OUTBOX_BACKOFF_CAP": 300.0,
    "OUTBOX_KEEP_HOURS": 24,
    # Close the Hibira connections of a removed member (apps that use
    # pusher:signin with the same user IDs).
    "TERMINATE_REMOVED": False,
    # Limits.
    "MAX_TEXT": 4000,
    "MAX_METADATA_BYTES": 8192,
    "MAX_MEMBERS": 500,
    "MAX_UPLOAD_BYTES": 10 * 1024 * 1024,
    "ALLOWED_UPLOAD_TYPES": None,  # e.g. ["image/png", "image/jpeg", "application/pdf"]
    "STORAGE": "default",  # alias in settings.STORAGES
    "UPLOAD_PATH": "hibira-chat",
    # Per user per minute; None turns a limit off.
    "SENDS_PER_MINUTE": 30,
    "READS_PER_MINUTE": 120,
}


@dataclass(frozen=True)
class ChatSettings:
    table_prefix: str
    authenticators: tuple[Callable[..., Any], ...]
    identity: Callable[..., Any]
    users: Callable[..., Any]
    tenant: Callable[..., Any] | None
    policy: Callable[..., Any] | None
    publish: str
    outbox_lease_seconds: int
    outbox_max_attempts: int
    outbox_backoff_base: float
    outbox_backoff_cap: float
    outbox_keep_hours: int
    terminate_removed: bool
    max_text: int
    max_metadata_bytes: int
    max_members: int
    max_upload_bytes: int
    allowed_upload_types: tuple[str, ...] | None
    storage: str
    upload_path: str
    sends_per_minute: int | None
    reads_per_minute: int | None


def _callable(value: Any) -> Any:
    if value is None or callable(value):
        return value
    return import_string(value)


def raw() -> dict[str, Any]:
    user = dict((getattr(django_settings, "HIBIRA", {}) or {}).get("CHAT") or {})
    unknown = set(user) - set(DEFAULTS)
    if unknown:
        raise ImproperlyConfigured(f'Unknown HIBIRA["CHAT"] setting(s): {", ".join(sorted(unknown))}')
    return {**DEFAULTS, **user}


def table_prefix() -> str:
    return str(raw()["TABLE_PREFIX"])


def get_chat_settings() -> ChatSettings:
    v = raw()
    if v["PUBLISH"] not in {"on_commit", "worker"}:
        raise ImproperlyConfigured('HIBIRA["CHAT"]["PUBLISH"] must be "on_commit" or "worker"')
    types = v["ALLOWED_UPLOAD_TYPES"]
    return ChatSettings(
        table_prefix=str(v["TABLE_PREFIX"]),
        authenticators=tuple(_callable(a) for a in v["AUTHENTICATORS"]),
        identity=_callable(v["IDENTITY"]),
        users=_callable(v["USERS"]),
        tenant=_callable(v["TENANT"]),
        policy=_callable(v["POLICY"]),
        publish=v["PUBLISH"],
        outbox_lease_seconds=int(v["OUTBOX_LEASE_SECONDS"]),
        outbox_max_attempts=int(v["OUTBOX_MAX_ATTEMPTS"]),
        outbox_backoff_base=float(v["OUTBOX_BACKOFF_BASE"]),
        outbox_backoff_cap=float(v["OUTBOX_BACKOFF_CAP"]),
        outbox_keep_hours=int(v["OUTBOX_KEEP_HOURS"]),
        terminate_removed=bool(v["TERMINATE_REMOVED"]),
        max_text=int(v["MAX_TEXT"]),
        max_metadata_bytes=int(v["MAX_METADATA_BYTES"]),
        max_members=int(v["MAX_MEMBERS"]),
        max_upload_bytes=int(v["MAX_UPLOAD_BYTES"]),
        allowed_upload_types=tuple(types) if types else None,
        storage=str(v["STORAGE"]),
        upload_path=str(v["UPLOAD_PATH"]).strip("/"),
        sends_per_minute=None if v["SENDS_PER_MINUTE"] is None else int(v["SENDS_PER_MINUTE"]),
        reads_per_minute=None if v["READS_PER_MINUTE"] is None else int(v["READS_PER_MINUTE"]),
    )
