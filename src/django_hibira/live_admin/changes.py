"""Tells admin pages when rows of an admin model are saved or deleted.

One event per model per transaction, sent once it commits, so saving a
record with twenty inline rows sends two events, not twenty-one.
"""

from __future__ import annotations

import contextvars
import threading
import time
from collections.abc import Iterable
from typing import Any

from django.db import transaction
from django.db.models.signals import post_delete, post_save

from ..streams import trigger
from .channels import list_channel, member_info
from .conf import get_admin_settings

EVENT = "changed"
MAX_CHANGES = 50

#: The user whose request is saving, set by LiveAdminMiddleware.
current_user: contextvars.ContextVar[Any] = contextvars.ContextVar("hibira_admin_user", default=None)

_local = threading.local()


def connect() -> None:
    post_save.connect(_saved, dispatch_uid="hibira_live_admin_saved")
    post_delete.connect(_deleted, dispatch_uid="hibira_live_admin_deleted")


def is_live(model: Any) -> bool:
    """Whether an admin site shows this model and it isn't excluded."""
    from django.contrib.admin.sites import all_sites

    s = get_admin_settings()
    if not (s.live_lists or s.live_records):
        return False
    opts = model._meta
    if opts.label_lower in s.exclude or opts.app_label in s.exclude:
        return False
    concrete = opts.concrete_model
    return any(
        m._meta.concrete_model is concrete and getattr(model_admin, "hibira_live", True)
        for site in all_sites
        for m, model_admin in site._registry.items()
    )


def changed(model: Any, pks: Iterable[Any] | None = None, *, action: str = "saved", using: str | None = None) -> None:
    """Tells admin pages about changes the model signals don't see, such as
    ``QuerySet.update()`` or raw SQL. Without ``pks`` the pages refresh."""
    if pks is None:
        _record(model, None, "refresh", using)
        return
    for pk in pks:
        _record(model, pk, action, using)


def _saved(sender: Any, instance: Any, created: bool = False, raw: bool = False, using: str | None = None, **kw: Any) -> None:
    if raw or not is_live(sender):
        return
    _record(sender, instance.pk, "created" if created else "saved", using)


def _deleted(sender: Any, instance: Any, using: str | None = None, **kw: Any) -> None:
    if not is_live(sender):
        return
    _record(sender, instance.pk, "deleted", using)


def _record(model: Any, pk: Any, action: str, using: str | None) -> None:
    opts = model._meta
    if opts.proxy:
        model = opts.concrete_model
    conn = transaction.get_connection(using)
    if not conn.in_atomic_block:
        _send({model: {pk: action}})
        return
    outer = conn.atomic_blocks[0] if getattr(conn, "atomic_blocks", None) else conn
    if getattr(_local, "atomic", None) is not outer:
        # A new transaction: anything left over was rolled back.
        _local.atomic = outer
        _local.pending = {}
        transaction.on_commit(_flush, using=using)
    rows = _local.pending.setdefault(model, {})
    if action == "saved" and rows.get(pk) == "created":
        return
    rows[pk] = action


def _flush() -> None:
    pending = getattr(_local, "pending", None) or {}
    _local.pending = {}
    _local.atomic = None
    if pending:
        _send(pending)


def _send(pending: dict[Any, dict[Any, str]]) -> None:
    user = current_user.get()
    by = {"id": str(user.pk), **member_info(user)} if user is not None and user.is_authenticated else None
    at = int(time.time() * 1000)
    for model, rows in pending.items():
        refresh = None in rows or len(rows) > MAX_CHANGES
        changes = [] if refresh else [{"pk": str(pk), "action": action} for pk, action in rows.items()]
        data = {"model": model._meta.label_lower, "changes": changes, "refresh": refresh, "by": by, "at": at}
        trigger(list_channel(model), EVENT, data, on_commit=False)
