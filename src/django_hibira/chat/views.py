"""JSON routes of spec/openapi.yaml. Include them at any prefix::

    path("api/chat/", include("django_hibira.chat.urls")),
"""

from __future__ import annotations

import functools
import json
import logging
import time
from typing import Any, Callable

import hibira
from django.core.cache import cache
from django.http import FileResponse, HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from . import serializers
from .auth import authenticate
from .conf import get_chat_settings
from .errors import ChatError
from .service import Chat, user_channel

logger = logging.getLogger("django_hibira.chat")

SPEC = "1.1"


def chat_for(request: HttpRequest) -> Chat:
    user = authenticate(request)
    if user is None:
        raise ChatError("unauthenticated", "Sign in to use the chat.")
    s = get_chat_settings()
    identity = s.identity(user)
    uid = str(identity["id"])
    tenant = s.tenant(request) if s.tenant else None
    chat = Chat(user_id=uid, tenant_id=None if tenant in (None, "") else str(tenant), request=request, settings=s)
    chat.identity = identity  # type: ignore[attr-defined]
    return chat


def _limit(chat: Chat, kind: str) -> None:
    per_minute = chat.settings.sends_per_minute if kind == "send" else chat.settings.reads_per_minute
    if not per_minute:
        return
    window = int(time.time() // 60)
    key = f"hibira-chat:{kind}:{chat.tenant_id or ''}:{chat.user_id}:{window}"
    if cache.add(key, 1, 70):
        count = 1
    else:
        try:
            count = cache.incr(key)
        except ValueError:
            cache.set(key, 1, 70)
            count = 1
    if count > per_minute:
        retry = 60 - int(time.time() % 60)
        raise ChatError("rate_limited", "Too many requests. Try again shortly.", headers={"Retry-After": str(retry)})


def _body(request: HttpRequest) -> dict[str, Any]:
    if not request.body:
        return {}
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        raise ChatError("invalid", "The body is not valid JSON.", status=400) from None
    if not isinstance(data, dict):
        raise ChatError("invalid", "The body must be a JSON object.", status=400)
    return data


def _int(request: HttpRequest, name: str, default: int | None = None) -> int | None:
    value = request.GET.get(name)
    if value in (None, ""):
        return default
    try:
        n = int(value)
    except ValueError:
        raise ChatError("invalid", f"{name} must be a whole number.", {name: ["Not a number."]}, status=400) from None
    if n < 0:
        raise ChatError("invalid", f"{name} must not be negative.", {name: ["Negative."]}, status=400)
    return n


def endpoint(methods: dict[str, tuple[str, Callable[..., HttpResponse]]]) -> Callable[..., HttpResponse]:
    """One URL, several methods: {"GET": ("read", handler), ...}."""

    @csrf_exempt  # CSRF is checked by the session authenticator, not for bearer tokens
    def view(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        try:
            entry = methods.get(request.method or "")
            if entry is None:
                raise ChatError("invalid", "Method not allowed.", status=405)
            kind, handler = entry
            chat = chat_for(request)
            _limit(chat, kind)
            response = handler(request, chat, *args, **kwargs)
        except ChatError as exc:
            response = exc.response()
        except Exception:
            logger.exception("hibira chat: %s %s failed", request.method, request.path)
            response = ChatError("error", "Something went wrong.", status=500).response()
        response["X-Hibira-Chat-Spec"] = SPEC
        response["Cache-Control"] = "no-store"
        return response

    return view


def _json(data: Any, status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})


# -- handlers -------------------------------------------------------------


def _me(request: HttpRequest, chat: Chat) -> HttpResponse:
    identity = dict(chat.identity)  # type: ignore[attr-defined]
    identity["id"] = chat.user_id
    identity.setdefault("avatar_url", None)
    return _json({"user": identity, "user_channel": user_channel(chat.user_id)})


def _list(request: HttpRequest, chat: Chat) -> HttpResponse:
    archived = request.GET.get("archived")
    rows, cursor = chat.list_conversations(
        cursor=request.GET.get("cursor") or None,
        limit=_int(request, "limit", 50) or 50,
        archived=archived in ("1", "true", "yes"),
    )
    return _json({"conversations": serializers.conversations(chat, rows), "next_cursor": cursor})


def _create(request: HttpRequest, chat: Chat) -> HttpResponse:
    conv, created = chat.create_conversation(_body(request))
    row = chat.get_conversation(conv.pk)
    return _json({"conversation": serializers.conversation(chat, row)}, 201 if created else 200)


def _show(request: HttpRequest, chat: Chat, conversation: str) -> HttpResponse:
    return _json({"conversation": serializers.conversation(chat, chat.get_conversation(conversation))})


def _update(request: HttpRequest, chat: Chat, conversation: str) -> HttpResponse:
    row = chat.update_conversation(conversation, _body(request))
    return _json({"conversation": serializers.conversation(chat, row)})


def _members(request: HttpRequest, chat: Chat, conversation: str) -> HttpResponse:
    rows = chat.list_members(conversation)
    names = chat.users([m.user_id for m in rows])
    return _json({"members": [serializers.member(m, names) for m in rows]})


def _add_member(request: HttpRequest, chat: Chat, conversation: str) -> HttpResponse:
    row = chat.add_member(conversation, _body(request))
    names = chat.users([row.user_id])
    return _json({"member": serializers.member(row, names)}, 201)


def _remove_member(request: HttpRequest, chat: Chat, conversation: str, user: str) -> HttpResponse:
    chat.remove_member(conversation, user)
    return HttpResponse(status=204)


def _messages(request: HttpRequest, chat: Chat, conversation: str) -> HttpResponse:
    result = chat.messages(
        conversation,
        after=_int(request, "after"),
        since_rev=_int(request, "since_rev"),
        before=_int(request, "before"),
        limit=_int(request, "limit", 50) or 50,
    )
    result["messages"] = serializers.messages(chat, result["messages"])
    if "changes" in result:
        result["changes"] = serializers.messages(chat, result["changes"])
    return _json(result)


def _send(request: HttpRequest, chat: Chat, conversation: str) -> HttpResponse:
    msg, created = chat.send(conversation, _body(request))
    return _json({"message": serializers.message(chat, msg)}, 201 if created else 200)


def _edit(request: HttpRequest, chat: Chat, conversation: str, seq: int) -> HttpResponse:
    return _json({"message": serializers.message(chat, chat.edit(conversation, seq, _body(request)))})


def _delete(request: HttpRequest, chat: Chat, conversation: str, seq: int) -> HttpResponse:
    return _json({"message": serializers.message(chat, chat.delete(conversation, seq))})


def _react(request: HttpRequest, chat: Chat, conversation: str, seq: int) -> HttpResponse:
    msg = chat.react(conversation, seq, _body(request).get("emoji"), add=True)
    return _json({"message": serializers.message(chat, msg)})


def _unreact(request: HttpRequest, chat: Chat, conversation: str, seq: int) -> HttpResponse:
    msg = chat.react(conversation, seq, request.GET.get("emoji"), add=False)
    return _json({"message": serializers.message(chat, msg)})


def _read(request: HttpRequest, chat: Chat, conversation: str) -> HttpResponse:
    last_read, unread = chat.read(conversation, _body(request).get("seq"))
    return _json({"last_read_seq": last_read, "unread": unread})


def _typing(request: HttpRequest, chat: Chat, conversation: str) -> HttpResponse:
    body = _body(request)
    chat.typing(conversation, body.get("step"), socket_id=request.headers.get("X-Hibira-Socket-Id") or body.get("socket_id"))
    return HttpResponse(status=204)


def _search(request: HttpRequest, chat: Chat, conversation: str) -> HttpResponse:
    rows = chat.search(conversation, request.GET.get("q"), limit=_int(request, "limit", 50) or 50)
    return _json({"messages": serializers.messages(chat, rows)})


def _upload(request: HttpRequest, chat: Chat, conversation: str) -> HttpResponse:
    att = chat.upload(conversation, request.FILES.get("file"))
    return _json({"attachment": serializers.attachment(att)}, 201)


def _download(request: HttpRequest, chat: Chat, attachment: str) -> HttpResponse:
    from django.core.files.storage import storages

    att = chat.attachment(attachment)
    try:
        handle = storages[att.disk].open(att.path, "rb")
    except FileNotFoundError:
        raise ChatError("not_found", "Attachment not found.") from None
    response = FileResponse(handle, as_attachment=not att.mime.startswith("image/"), filename=att.name, content_type=att.mime)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


def _channel_auth(request: HttpRequest, chat: Chat) -> HttpResponse:
    from . import channels

    channel = request.POST.get("channel_name", "")
    socket_id = request.POST.get("socket_id", "")
    result = channels.authorize_for(chat, channel)
    if not result:
        raise ChatError("forbidden", "You can't subscribe to this channel.")
    from ..client import get_client

    try:
        if channel.startswith("presence-"):
            return _json(get_client().authenticate_channel(channel, socket_id, result))
        return _json(get_client().authenticate_channel(channel, socket_id))
    except hibira.HibiraError:
        raise ChatError("invalid", "Invalid socket_id or channel.", status=400) from None


me = endpoint({"GET": ("read", _me)})
conversations = endpoint({"GET": ("read", _list), "POST": ("send", _create)})
conversation = endpoint({"GET": ("read", _show), "PATCH": ("send", _update)})
members = endpoint({"GET": ("read", _members), "POST": ("send", _add_member)})
member = endpoint({"DELETE": ("send", _remove_member)})
messages = endpoint({"GET": ("read", _messages), "POST": ("send", _send)})
message = endpoint({"PATCH": ("send", _edit), "DELETE": ("send", _delete)})
reactions = endpoint({"POST": ("send", _react), "DELETE": ("send", _unreact)})
read = endpoint({"POST": ("read", _read)})
typing = endpoint({"POST": ("read", _typing)})
search = endpoint({"GET": ("read", _search)})
attachments = endpoint({"POST": ("send", _upload)})
attachment = endpoint({"GET": ("read", _download)})
channel_auth = endpoint({"POST": ("read", _channel_auth)})
