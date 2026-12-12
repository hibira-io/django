"""Who may subscribe to the chat's channels.

- ``private-chat.{conversation}``: current members only (same tenant).
- ``presence-chat.{conversation}``: the same, with the member's name.
- ``private-chat-user.{user}``: that user only.

``POST /hibira/auth`` (django_hibira.urls) and ``POST <chat prefix>/auth``
both use this. The chat route also accepts the chat's own authenticators
(bearer tokens), so mobile apps can use it.
"""

from __future__ import annotations

from typing import Any

PREFIXES = ("private-chat.", "presence-chat.", "private-chat-user.")


def is_chat_channel(channel: str) -> bool:
    return channel.startswith(PREFIXES)


def authorize_for(chat: Any, channel: str) -> Any:
    if channel.startswith("private-chat-user."):
        return channel == f"private-chat-user.{chat.user_id}"
    for prefix in ("private-chat.", "presence-chat."):
        if channel.startswith(prefix):
            cid = channel[len(prefix):]
            if not cid or not chat.is_member(cid):
                return False
            try:
                chat.allow("view", chat.membership(cid).conversation)
            except Exception:  # noqa: BLE001
                return False
            if prefix == "presence-chat.":
                identity = getattr(chat, "identity", None) or {}
                return {"user_id": chat.user_id, "user_info": {"name": identity.get("name") or chat.user_id}}
            return True
    return False


def authorize(request: Any, channel: str) -> Any:
    """For django_hibira.views.channel_auth (session users)."""
    from .errors import ChatError
    from .views import chat_for

    try:
        chat = chat_for(request)
    except ChatError:
        return False
    return authorize_for(chat, channel)
