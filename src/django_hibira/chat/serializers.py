"""JSON shapes of spec/openapi.yaml."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .models import Attachment, Member, Mention, Message, Reaction
from .service import Chat, conversation_channel, iso


def member(row: Member, names: dict[str, dict[str, Any]]) -> dict[str, Any]:
    who = names.get(row.user_id) or {}
    return {
        "user_id": row.user_id,
        "role": row.role,
        "name": who.get("name") or row.user_id,
        "avatar_url": who.get("avatar_url"),
        "last_read_seq": row.last_read_seq,
        "joined_at": iso(row.joined_at),
    }


def conversations(chat: Chat, rows: list[Member], with_members: bool = True) -> list[dict[str, Any]]:
    ids = [r.conversation_id for r in rows]
    members: dict[str, list[Member]] = defaultdict(list)
    if with_members and ids:
        for m in Member.objects.filter(conversation_id__in=ids, left_at__isnull=True).order_by("joined_at", "pk"):
            members[m.conversation_id].append(m)
    names = chat.users([m.user_id for ms in members.values() for m in ms])
    now = timezone.now()
    out = []
    for r in rows:
        c = r.conversation
        item: dict[str, Any] = {
            "id": c.pk,
            "type": c.type,
            "title": c.title,
            "visibility": c.visibility,
            "metadata": c.metadata,
            "last_seq": c.last_seq,
            "rev": c.rev,
            "unread": int(getattr(r, "unread_count", 0) or 0),
            "last_read_seq": r.last_read_seq,
            "last_message_at": iso(c.last_message_at),
            "muted": bool(r.muted_until and r.muted_until > now),
            "muted_until": iso(r.muted_until),
            "archived": r.archived_at is not None,
            "role": r.role,
            "channel": conversation_channel(c.pk),
            "created_at": iso(c.created_at),
        }
        if with_members:
            item["members"] = [member(m, names) for m in members.get(c.pk, [])]
        out.append(item)
    return out


def conversation(chat: Chat, row: Member) -> dict[str, Any]:
    return conversations(chat, [row])[0]


def _attachment_url(att: Attachment) -> str:
    try:
        return reverse("hibira_chat:attachment", args=[att.pk])
    except NoReverseMatch:
        return ""


def messages(chat: Chat, rows: list[Message]) -> list[dict[str, Any]]:
    ids = [m.pk for m in rows]
    reactions: dict[str, dict[str, list[str]]] = defaultdict(dict)
    attachments: dict[str, list[dict[str, Any]]] = defaultdict(list)
    mentions: dict[str, list[str]] = defaultdict(list)
    if ids:
        for r in Reaction.objects.filter(message_id__in=ids).order_by("created_at", "pk"):
            reactions[r.message_id].setdefault(r.emoji, []).append(r.user_id)
        for a in Attachment.objects.filter(message_id__in=ids).order_by("created_at", "pk"):
            attachments[a.message_id].append(
                {"id": a.pk, "name": a.name, "mime": a.mime, "size": a.size, "url": _attachment_url(a)}
            )
        for m in Mention.objects.filter(message_id__in=ids).order_by("pk"):
            mentions[m.message_id].append(m.user_id)
    names = chat.users([m.sender_id for m in rows if m.sender_id])
    out = []
    for m in rows:
        who = names.get(m.sender_id or "") or {}
        out.append(
            {
                "id": m.pk,
                "seq": m.seq,
                "rev": m.rev,
                "sender": m.sender_id,
                "name": who.get("name") or (m.sender_id or ""),
                "kind": m.kind,
                "text": m.text,
                "metadata": m.metadata,
                "reply_to": m.reply_to_seq,
                "forwarded_from": m.forwarded_from,
                "client_id": m.client_id,
                "reactions": reactions.get(m.pk, {}),
                "attachments": attachments.get(m.pk, []),
                "mentions": mentions.get(m.pk, []),
                "created_at": iso(m.created_at),
                "edited_at": iso(m.edited_at),
                "deleted_at": iso(m.deleted_at),
            }
        )
    return out


def message(chat: Chat, row: Message) -> dict[str, Any]:
    return messages(chat, [row])[0]


def attachment(att: Attachment) -> dict[str, Any]:
    return {"id": att.pk, "name": att.name, "mime": att.mime, "size": att.size, "url": _attachment_url(att)}
