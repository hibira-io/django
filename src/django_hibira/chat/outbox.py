"""The transactional outbox.

Every change writes its hint rows in the same transaction (``enqueue``).
After the commit they are published right away (``PUBLISH: "on_commit"``)
and ``manage.py hibira_chat_outbox`` publishes whatever is left: rows whose
first try failed, or all rows with ``PUBLISH: "worker"``.

Rows are claimed with a lease (a conditional UPDATE on ``claimed_until``),
so two workers never publish the same row at once and a crashed worker's
rows are retried when the lease runs out. Failures back off exponentially
(base × 2^attempts, capped, with jitter); after ``OUTBOX_MAX_ATTEMPTS`` a
row is dead (kept, with ``dead_at`` and the error class) until retried by
hand with ``--retry-dead``. Delivery is at least once: hints are idempotent.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .conf import get_chat_settings
from .models import Outbox

logger = logging.getLogger("django_hibira.chat")

#: Pseudo event: close the Hibira connections of user ``channel[5:]``.
TERMINATE = "hibira:terminate"


def enqueue(channel: str, event: str, payload: dict[str, Any]) -> Outbox:
    row = Outbox.objects.create(channel=channel, event=event, payload=payload)
    if get_chat_settings().publish == "on_commit":
        transaction.on_commit(lambda: _publish_after_commit([row.pk]))
    return row


def _publish_after_commit(ids: list[int]) -> None:
    from ..conf import get_settings

    if not get_settings().active:
        return
    try:
        publish(ids=ids)
    except Exception:  # the worker retries; never break the request
        logger.exception("hibira chat: publishing hints after commit failed")


def _due(now: Any) -> Q:
    return Q(published_at__isnull=True, dead_at__isnull=True, available_at__lte=now) & (
        Q(claimed_until__isnull=True) | Q(claimed_until__lt=now)
    )


def claim(limit: int = 100, ids: Iterable[int] | None = None) -> list[Outbox]:
    """Claims up to ``limit`` due rows for this worker (lease) and returns them."""
    s = get_chat_settings()
    now = timezone.now()
    candidates = Outbox.objects.filter(_due(now))
    if ids is not None:
        candidates = candidates.filter(pk__in=list(ids))
    claimed = []
    until = now + timedelta(seconds=s.outbox_lease_seconds)
    for pk in candidates.order_by("pk").values_list("pk", flat=True)[:limit]:
        if Outbox.objects.filter(_due(now), pk=pk).update(claimed_until=until) == 1:
            claimed.append(pk)
    rows = list(Outbox.objects.filter(pk__in=claimed).order_by("pk"))
    for row in rows:
        row._lease = until  # type: ignore[attr-defined]
    return rows


def backoff(attempts: int) -> float:
    s = get_chat_settings()
    delay = min(s.outbox_backoff_cap, s.outbox_backoff_base * (2 ** max(0, attempts - 1)))
    return delay * random.uniform(0.8, 1.2)


def _error_label(exc: Exception) -> str:
    status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
    label = type(exc).__name__ + (f" (HTTP {status})" if status else "")
    return label[:500]


def _done(row: Outbox) -> None:
    Outbox.objects.filter(pk=row.pk, claimed_until=row._lease).update(  # type: ignore[attr-defined]
        published_at=timezone.now(), claimed_until=None, last_error=None
    )


def _failed(row: Outbox, exc: Exception) -> None:
    s = get_chat_settings()
    attempts = row.attempts + 1
    now = timezone.now()
    fields: dict[str, Any] = {"attempts": attempts, "claimed_until": None, "last_error": _error_label(exc)}
    if attempts >= s.outbox_max_attempts:
        fields["dead_at"] = now
    else:
        fields["available_at"] = now + timedelta(seconds=backoff(attempts))
    Outbox.objects.filter(pk=row.pk, claimed_until=row._lease).update(**fields)  # type: ignore[attr-defined]
    logger.warning("hibira chat: hint %s failed (%s), attempt %s", row.pk, fields["last_error"], attempts)


def publish(limit: int = 100, ids: Iterable[int] | None = None, client: Any = None) -> tuple[int, int]:
    """Claims and publishes due rows. Returns (published, failed)."""
    if client is None:
        from ..client import get_client

        client = get_client()
    rows = claim(limit=limit, ids=ids)
    ok = failed = 0
    events = [r for r in rows if r.event != TERMINATE]
    for row in rows:
        if row.event == TERMINATE:
            try:
                client.terminate_user_connections(row.channel.removeprefix("user:"))
                _done(row)
                ok += 1
            except Exception as exc:  # noqa: BLE001
                _failed(row, exc)
                failed += 1
    for i in range(0, len(events), 10):
        chunk = events[i : i + 10]
        try:
            if len(chunk) == 1:
                client.trigger(chunk[0].channel, chunk[0].event, chunk[0].payload)
            else:
                client.trigger_batch([{"channel": r.channel, "name": r.event, "data": r.payload} for r in chunk])
            for row in chunk:
                _done(row)
            ok += len(chunk)
        except Exception as exc:  # noqa: BLE001
            for row in chunk:
                _failed(row, exc)
            failed += len(chunk)
    return ok, failed


def status() -> dict[str, Any]:
    now = timezone.now()
    pending = Outbox.objects.filter(published_at__isnull=True, dead_at__isnull=True)
    oldest = pending.order_by("created_at").values_list("created_at", flat=True).first()
    return {
        "pending": pending.count(),
        "due": Outbox.objects.filter(_due(now)).count(),
        "dead": Outbox.objects.filter(dead_at__isnull=False).count(),
        "published": Outbox.objects.filter(published_at__isnull=False).count(),
        "oldest_pending_seconds": int((now - oldest).total_seconds()) if oldest else None,
    }


def retry_dead() -> int:
    return Outbox.objects.filter(dead_at__isnull=False, published_at__isnull=True).update(
        dead_at=None, attempts=0, available_at=timezone.now(), claimed_until=None
    )


def prune(hours: int | None = None) -> int:
    keep = get_chat_settings().outbox_keep_hours if hours is None else hours
    cutoff = timezone.now() - timedelta(hours=keep)
    deleted, _ = Outbox.objects.filter(published_at__lt=cutoff).delete()
    return deleted
