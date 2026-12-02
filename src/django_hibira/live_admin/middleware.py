"""Puts the live admin on every admin page.

Add it after AuthenticationMiddleware::

    MIDDLEWARE = [
        ...
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django_hibira.live_admin.middleware.LiveAdminMiddleware",
        ...
    ]

It works with the stock admin and with themes such as django-unfold, since
it adds a few tags before ``</head>`` rather than overriding templates.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from django.contrib.admin.utils import unquote
from django.core import signing
from django.http import HttpRequest, HttpResponse
from django.template import Context
from django.templatetags.static import static
from django.utils.html import format_html, json_script
from django.utils.translation import gettext as _

from ..conf import get_settings
from ..templatetags.hibira import hibira_scripts
from . import channels
from .changes import current_user, is_live
from .conf import get_admin_settings

SINCE_SALT = "django_hibira.live_admin.since"


class LiveAdminMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        token = current_user.set(getattr(request, "user", None))
        try:
            response = self.get_response(request)
        finally:
            current_user.reset(token)
        if _wants_live_admin(request, response):
            config = page_config(request)
            if config is not None:
                _inject(request, response, config)
        return response


def _wants_live_admin(request: HttpRequest, response: HttpResponse) -> bool:
    match = getattr(request, "resolver_match", None)
    if match is None or match.app_name != "admin":
        return False
    if response.status_code != 200 or getattr(response, "streaming", False):
        return False
    if not response.get("Content-Type", "").startswith("text/html"):
        return False
    if "_popup" in request.GET or request.headers.get("X-Hibira-Refresh"):
        return False
    return get_settings().configured and channels.can_use(request)


def page_config(request: HttpRequest) -> dict[str, Any] | None:
    """What live-admin.js needs to know about this page."""
    s = get_admin_settings()
    user = request.user
    match = request.resolver_match
    model_admin = getattr(match.func, "model_admin", None)
    url_name = match.url_name or ""
    page: dict[str, Any] = {"kind": "other"}

    if model_admin is not None and getattr(model_admin, "hibira_live", True):
        model = model_admin.model
        live = is_live(model)
        if url_name.endswith("_changelist"):
            page = {"kind": "list"}
            if live and s.live_lists:
                page["list"] = channels.list_channel(model._meta.concrete_model)
        elif url_name.endswith("_change") and "object_id" in match.kwargs:
            pk = unquote(match.kwargs["object_id"])
            locking = s.locks and getattr(model_admin, "hibira_lock", True)
            page = {
                "kind": "change",
                "pk": str(pk),
                "record": channels.record_channel(model._meta.concrete_model, pk),
                "locking": locking,
                "lock": locking and model_admin.has_change_permission(request),
                "presence": s.presence,
            }
            if live and s.live_records:
                page["list"] = channels.list_channel(model._meta.concrete_model)
        if page["kind"] != "other":
            page["model"] = model._meta.label_lower
            page["verbose"] = str(model._meta.verbose_name)

    if page["kind"] != "change" and s.presence:
        page["room"] = channels.page_channel(request.path)

    return {
        "me": {"id": str(user.pk), **channels.member_info(user)},
        "since": signing.TimestampSigner(salt=SINCE_SALT).sign(str(int(time.time() * 1000))),
        "online": channels.ONLINE if s.online else None,
        "notifications": channels.user_channel(user) if s.notifications else None,
        "page": page,
        "strings": _strings(),
    }


def _inject(request: HttpRequest, response: HttpResponse, config: dict[str, Any]) -> None:
    charset = response.charset or "utf-8"
    html = response.content.decode(charset, errors="replace")
    index = html.lower().rfind("</head>")
    if index < 0:
        return
    tags = []
    if "django_hibira/hibira.js" not in html:
        tags.append(hibira_scripts(Context({"request": request})))
    tags.append(format_html('<link rel="stylesheet" href="{}">', static("django_hibira/admin/live-admin.css")))
    tags.append(json_script(config, "hibira-admin-config"))
    tags.append(format_html('<script src="{}" defer></script>', static("django_hibira/admin/live-admin.js")))
    html = html[:index] + "\n".join(tags) + "\n" + html[index:]
    response.content = html.encode(charset)
    if response.has_header("Content-Length"):
        response["Content-Length"] = str(len(response.content))


def _strings() -> dict[str, str]:
    return {
        "online": _("%(count)s online"),
        "onlineTitle": _("Online in the admin"),
        "you": _("you"),
        "viewing": _("Also here"),
        "editingBy": _("%(name)s is editing this %(model)s."),
        "lockedHint": _("Saving is off so you don't overwrite each other. You get it as soon as they leave."),
        "editAnyway": _("Edit anyway"),
        "yourTurn": _("%(name)s left. You can edit now."),
        "savedBy": _("%(name)s saved this %(model)s %(time)s."),
        "savedSomeone": _("This %(model)s was saved %(time)s."),
        "savedHint": _("Reload to see the changes before you edit."),
        "deletedBy": _("%(name)s deleted this %(model)s."),
        "deletedSomeone": _("This %(model)s was deleted."),
        "reload": _("Reload"),
        "updates": _("%(count)s rows changed"),
        "update": _("1 row changed"),
        "refresh": _("Refresh"),
        "dismiss": _("Dismiss"),
        "justNow": _("just now"),
        "connected": _("Live"),
        "disconnected": _("Reconnecting…"),
        "editors": _("Editing"),
    }
