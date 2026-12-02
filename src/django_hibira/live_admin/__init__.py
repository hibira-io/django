"""Live Django admin over Hibira.

Add ``"django_hibira.live_admin"`` to INSTALLED_APPS and
``"django_hibira.live_admin.middleware.LiveAdminMiddleware"`` to MIDDLEWARE.
Every admin page then shows who is online and who else is on the page;
change forms take an edit lock and say when someone else saves; change lists
refresh when rows change. Works with the stock admin and django-unfold.
"""

from __future__ import annotations

from typing import Any

LEVELS = ("info", "success", "warning", "error")


def notify(
    users: Any,
    message: str,
    *,
    title: str | None = None,
    level: str = "info",
    url: str | None = None,
    on_commit: bool | None = None,
) -> None:
    """Shows a toast on every admin page the user (or users) has open::

        notify(order.assignee, f"Order {order.pk} is ready to ship", url=order_admin_url, level="success")

    Sent after the transaction commits, unless ``on_commit=False``. Pages
    that aren't open don't get it later; use Django's messages or your own
    model for notifications that must be kept.
    """
    from ..streams import trigger
    from .channels import user_channel

    if level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    if isinstance(users, (list, tuple, set, frozenset)) or hasattr(users, "model"):
        targets = list(users)
    else:
        targets = [users]
    names = sorted({user_channel(u) for u in targets})
    data = {"title": title, "message": str(message), "level": level, "url": url}
    for start in range(0, len(names), 100):
        trigger(names[start : start + 100], "notification", data, on_commit=on_commit)


def changed(model: Any, pks: Any = None, *, action: str = "saved", using: str | None = None) -> None:
    """Tells admin pages about changes the model signals don't see, such as
    ``QuerySet.update()``. Without ``pks`` their change lists refresh."""
    from .changes import changed as _changed

    _changed(model, pks, action=action, using=using)


__all__ = ["changed", "notify"]
