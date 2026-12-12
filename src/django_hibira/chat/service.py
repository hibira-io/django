"""Chat operations on your database. Views call these; so can your own code
(``Chat.for_user(user_id)``) for system messages, imports or bots.

Each change runs in one transaction: it bumps the conversation's ``rev``
(and ``last_seq`` for a new message) with a conditional UPDATE first, which
takes the row lock on PostgreSQL/MySQL and the write lock on SQLite, then
writes the rows and the outbox hints. Hints never carry message text.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from datetime import timezone as dt_timezone
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Count, F, IntegerField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import outbox
from .conf import ChatSettings, get_chat_settings
from .errors import ChatError, forbidden, invalid, not_found
from .models import Attachment, Block, Conversation, Member, Mention, Message, Reaction

MANAGERS = {"owner", "admin"}


def user_channel(user_id: str) -> str:
    return f"private-chat-user.{user_id}"


def conversation_channel(conversation_id: str) -> str:
    return f"private-chat.{conversation_id}"


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")


class _Replay(Exception):
    def __init__(self, message: Message) -> None:
        self.message = message


@dataclass
class Chat:
    """The chat as one user sees it."""

    user_id: str
    tenant_id: str | None = None
    request: Any = None
    settings: ChatSettings = field(default_factory=get_chat_settings)

    @classmethod
    def for_user(cls, user_id: Any, tenant_id: str | None = None, request: Any = None) -> Chat:
        return cls(user_id=str(user_id), tenant_id=tenant_id, request=request)

    # -- lookups -------------------------------------------------------

    def users(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        ids = sorted({i for i in ids if i})
        if not ids:
            return {}
        return self.settings.users(ids, self.request)

    def allow(self, action: str, conversation: Conversation | None = None, message: Message | None = None) -> None:
        policy = self.settings.policy
        if policy is not None and not policy(self.request, action, conversation, message):
            raise forbidden()

    def _conversations(self):
        return Conversation.objects.filter(tenant_id=self.tenant_id)

    def membership(self, conversation_id: str) -> Member:
        """The user's current membership, or 404 (never 403: IDs can't be probed)."""
        member = (
            Member.objects.select_related("conversation")
            .filter(
                conversation_id=str(conversation_id),
                user_id=self.user_id,
                left_at__isnull=True,
                conversation__tenant_id=self.tenant_id,
            )
            .first()
        )
        if member is None:
            raise not_found()
        return member

    def is_member(self, conversation_id: str) -> bool:
        try:
            self.membership(conversation_id)
            return True
        except ChatError:
            return False

    def _bump(self, conversation_id: str, message: bool = False, at: datetime | None = None) -> tuple[int, int]:
        """Bumps rev (and last_seq) under the row lock; returns (rev, last_seq)."""
        fields: dict[str, Any] = {"rev": F("rev") + 1}
        if message:
            fields["last_seq"] = F("last_seq") + 1
            fields["last_message_at"] = at or timezone.now()
        Conversation.objects.filter(pk=conversation_id).update(**fields)
        rev, last_seq = Conversation.objects.filter(pk=conversation_id).values_list("rev", "last_seq").get()
        return rev, last_seq

    def _hint_members(self, conversation_id: str, event: str, payload: dict[str, Any]) -> None:
        for uid in Member.objects.filter(conversation_id=conversation_id, left_at__isnull=True).values_list("user_id", flat=True):
            outbox.enqueue(user_channel(uid), event, payload)

    # -- validation ----------------------------------------------------

    def _text(self, value: Any, required: bool = True) -> str:
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise invalid("text", "text must be a string.")
        if required and not value.strip():
            raise invalid("text", "text is required.")
        if len(value) > self.settings.max_text:
            raise invalid("text", f"text may have at most {self.settings.max_text} characters.")
        return value

    def _metadata(self, value: Any) -> dict[str, Any] | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise invalid("metadata", "metadata must be an object.")
        if len(json.dumps(value)) > self.settings.max_metadata_bytes:
            raise invalid("metadata", f"metadata may have at most {self.settings.max_metadata_bytes} bytes.")
        return value

    def _user_ids(self, value: Any, name: str = "members") -> list[str]:
        if not isinstance(value, list) or not all(isinstance(v, (str, int)) and not isinstance(v, bool) for v in value):
            raise invalid(name, f"{name} must be a list of user IDs.")
        ids = []
        for v in value:
            s = str(v)
            if not s or len(s) > 64:
                raise invalid(name, "User IDs have 1 to 64 characters.")
            if s != self.user_id and s not in ids:
                ids.append(s)
        return ids

    def _known(self, ids: list[str], name: str = "members") -> dict[str, dict[str, Any]]:
        found = self.users(ids)
        unknown = [i for i in ids if i not in found]
        if unknown:
            raise invalid(name, "Unknown user ID(s): " + ", ".join(unknown[:10]))
        return found

    # -- conversations -------------------------------------------------

    def create_conversation(self, data: dict[str, Any]) -> tuple[Conversation, bool]:
        kind = data.get("type")
        if kind not in ("direct", "group"):
            raise invalid("type", 'type must be "direct" or "group".')
        others = self._user_ids(data.get("members", []))
        self.allow("create")
        if kind == "direct":
            if len(others) != 1:
                raise invalid("members", "A direct conversation has exactly one other member.")
            other = others[0]
            self._known(others)
            if Block.objects.filter(Q(user_id=self.user_id, blocked_id=other) | Q(user_id=other, blocked_id=self.user_id)).exists():
                raise forbidden("You can't message this person.")
            pair = sorted([self.user_id, other])
            key = f"{self.tenant_id or ''}|{pair[0]}|{pair[1]}"
            existing = self._conversations().filter(direct_key=key).first()
            if existing is not None:
                self._rejoin(existing)
                return existing, False
            try:
                with transaction.atomic():
                    conv = Conversation.objects.create(
                        type="direct", direct_key=key, tenant_id=self.tenant_id, created_by=self.user_id,
                        metadata=self._metadata(data.get("metadata")),
                    )
                    Member.objects.create(conversation=conv, user_id=self.user_id, role="member")
                    Member.objects.create(conversation=conv, user_id=other, role="member")
                    for uid in pair:
                        outbox.enqueue(user_channel(uid), "conversation", {"id": conv.pk, "rev": conv.rev})
                return conv, True
            except IntegrityError:
                existing = self._conversations().filter(direct_key=key).first()
                if existing is None:
                    raise
                self._rejoin(existing)
                return existing, False

        if len(others) + 1 > self.settings.max_members:
            raise invalid("members", f"A conversation has at most {self.settings.max_members} members.")
        self._known(others)
        title = data.get("title")
        if title is not None and (not isinstance(title, str) or len(title) > 200):
            raise invalid("title", "title is a string of at most 200 characters.")
        visibility = data.get("visibility", "private")
        if visibility not in ("private", "public"):
            raise invalid("visibility", 'visibility must be "private" or "public".')
        with transaction.atomic():
            conv = Conversation.objects.create(
                type="group", title=title, visibility=visibility, tenant_id=self.tenant_id,
                created_by=self.user_id, metadata=self._metadata(data.get("metadata")),
            )
            Member.objects.bulk_create(
                [Member(conversation=conv, user_id=self.user_id, role="owner")]
                + [Member(conversation=conv, user_id=uid, role="member") for uid in others]
            )
            for uid in [self.user_id, *others]:
                outbox.enqueue(user_channel(uid), "conversation", {"id": conv.pk, "rev": conv.rev})
        return conv, True

    def _rejoin(self, conv: Conversation) -> None:
        Member.objects.filter(conversation=conv, user_id=self.user_id, left_at__isnull=False).update(
            left_at=None, joined_at=timezone.now()
        )

    def list_conversations(self, cursor: str | None = None, limit: int = 50, archived: bool | None = None) -> tuple[list[Member], str | None]:
        limit = max(1, min(100, limit))
        members = (
            Member.objects.select_related("conversation")
            .filter(user_id=self.user_id, left_at__isnull=True, conversation__tenant_id=self.tenant_id)
            .annotate(activity=Coalesce("conversation__last_message_at", "conversation__created_at"))
        )
        if archived:
            members = members.filter(archived_at__isnull=False)
        else:
            members = members.filter(archived_at__isnull=True)
        if cursor:
            try:
                stamp, cid = cursor.split("~", 1)
                at = parse_datetime(stamp)
            except ValueError:
                at = None
            if at is None:
                raise invalid("cursor", "Unknown cursor.")
            members = members.filter(Q(activity__lt=at) | Q(activity=at, conversation_id__lt=cid))
        members = self._with_unread(members)
        rows = list(members.order_by("-activity", "-conversation_id")[: limit + 1])
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = f"{iso(last.activity)}~{last.conversation_id}"
        return rows, next_cursor

    def _with_unread(self, members):
        unread = (
            Message.objects.filter(
                conversation_id=OuterRef("conversation_id"),
                seq__gt=OuterRef("last_read_seq"),
                kind="text",
                deleted_at__isnull=True,
            )
            .exclude(sender_id=self.user_id)
            .order_by()
            .values("conversation_id")
            .annotate(c=Count("*"))
            .values("c")
        )
        return members.annotate(unread_count=Coalesce(Subquery(unread, output_field=IntegerField()), Value(0)))

    def get_conversation(self, conversation_id: str) -> Member:
        member = self.membership(conversation_id)
        self.allow("view", member.conversation)
        return self._with_unread(Member.objects.select_related("conversation").filter(pk=member.pk)).get()

    def update_conversation(self, conversation_id: str, data: dict[str, Any]) -> Member:
        member = self.membership(conversation_id)
        conv = member.conversation
        shared = {k: data[k] for k in ("title", "metadata") if k in data}
        if shared:
            if conv.type == "direct" and "title" in shared:
                raise forbidden("Direct conversations have no title.")
            if member.role not in MANAGERS:
                raise forbidden("Only owners and admins can change the conversation.")
            self.allow("update", conv)
            if "title" in shared and shared["title"] is not None and (not isinstance(shared["title"], str) or len(shared["title"]) > 200):
                raise invalid("title", "title is a string of at most 200 characters.")
            if "metadata" in shared:
                shared["metadata"] = self._metadata(shared["metadata"])
        own: dict[str, Any] = {}
        if "muted_until" in data:
            value = data["muted_until"]
            at = parse_datetime(value) if isinstance(value, str) else None
            if value is not None and at is None:
                raise invalid("muted_until", "muted_until is an ISO 8601 time or null.")
            own["muted_until"] = at
        if "archived" in data:
            if not isinstance(data["archived"], bool):
                raise invalid("archived", "archived is true or false.")
            own["archived_at"] = timezone.now() if data["archived"] else None
        with transaction.atomic():
            if shared:
                rev, _ = self._bump(conv.pk)
                Conversation.objects.filter(pk=conv.pk).update(**shared)
                self._hint_members(conv.pk, "conversation", {"id": conv.pk, "rev": rev})
            if own:
                Member.objects.filter(pk=member.pk).update(**own)
                outbox.enqueue(user_channel(self.user_id), "conversation", {"id": conv.pk, "rev": conv.rev})
        return self.get_conversation(conv.pk)

    # -- members -------------------------------------------------------

    def list_members(self, conversation_id: str) -> list[Member]:
        member = self.membership(conversation_id)
        self.allow("view", member.conversation)
        return list(Member.objects.filter(conversation_id=member.conversation_id, left_at__isnull=True).order_by("joined_at", "pk"))

    def add_member(self, conversation_id: str, data: dict[str, Any]) -> Member:
        user_id = data.get("user_id")
        if not isinstance(user_id, (str, int)) or isinstance(user_id, bool) or not str(user_id) or len(str(user_id)) > 64:
            raise invalid("user_id", "user_id is required.")
        user_id = str(user_id)
        role = data.get("role", "member")
        if role not in ("admin", "member"):
            raise invalid("role", 'role must be "admin" or "member".')
        if user_id == self.user_id:
            # Joining a public group yourself.
            conv = self._conversations().filter(pk=str(conversation_id), type="group", visibility="public").first()
            if conv is None:
                if self.is_member(conversation_id):
                    return self.membership(conversation_id)
                raise not_found()
            role = "member"
        else:
            me = self.membership(conversation_id)
            conv = me.conversation
            if conv.type == "direct":
                raise forbidden("Direct conversations have two members.")
            if me.role not in MANAGERS:
                raise forbidden("Only owners and admins can add members.")
            self._known([user_id], "user_id")
        self.allow("manage_members", conv)
        if Member.objects.filter(conversation=conv, left_at__isnull=True).count() >= self.settings.max_members:
            raise invalid("user_id", f"A conversation has at most {self.settings.max_members} members.")
        with transaction.atomic():
            rev, _ = self._bump(conv.pk)
            row, created = Member.objects.get_or_create(conversation=conv, user_id=user_id, defaults={"role": role})
            if not created and row.left_at is not None:
                row.left_at = None
                row.role = role
                row.joined_at = timezone.now()
                row.archived_at = None
                row.save(update_fields=["left_at", "role", "joined_at", "archived_at"])
            self._hint_members(conv.pk, "conversation", {"id": conv.pk, "rev": rev})
        return row

    def remove_member(self, conversation_id: str, user_id: str) -> None:
        me = self.membership(conversation_id)
        conv = me.conversation
        user_id = str(user_id)
        if user_id != self.user_id:
            if conv.type == "direct" or me.role not in MANAGERS:
                raise forbidden("Only owners and admins can remove members.")
            target = Member.objects.filter(conversation=conv, user_id=user_id, left_at__isnull=True).first()
            if target is None:
                raise not_found("Member")
            if target.role == "owner" and me.role != "owner":
                raise forbidden("Admins can't remove the owner.")
            self.allow("manage_members", conv)
        else:
            target = me
        with transaction.atomic():
            rev, _ = self._bump(conv.pk)
            Member.objects.filter(pk=target.pk).update(left_at=timezone.now())
            if target.role == "owner":
                heir = (
                    list(Member.objects.filter(conversation=conv, left_at__isnull=True, role="admin").order_by("joined_at", "pk")[:1])
                    or list(Member.objects.filter(conversation=conv, left_at__isnull=True).order_by("joined_at", "pk")[:1])
                )
                if heir:
                    Member.objects.filter(pk=heir[0].pk).update(role="owner")
            outbox.enqueue(conversation_channel(conv.pk), "member.removed", {"user": user_id})
            outbox.enqueue(user_channel(user_id), "conversation.removed", {"id": conv.pk})
            self._hint_members(conv.pk, "conversation", {"id": conv.pk, "rev": rev})
            if self.settings.terminate_removed:
                outbox.enqueue("user:" + user_id, outbox.TERMINATE, {})

    # -- messages ------------------------------------------------------

    def messages(self, conversation_id: str, after: int | None = None, since_rev: int | None = None,
                 before: int | None = None, limit: int = 50) -> dict[str, Any]:
        member = self.membership(conversation_id)
        conv = member.conversation
        self.allow("view", conv)
        limit = max(1, min(100, limit))
        rev, last_seq = Conversation.objects.filter(pk=conv.pk).values_list("rev", "last_seq").get()
        base = Message.objects.filter(conversation_id=conv.pk)
        out: dict[str, Any] = {"rev": rev, "last_seq": last_seq}
        if before is not None:
            rows = list(base.filter(seq__lt=before).order_by("-seq")[: limit + 1])
            out["has_more"] = len(rows) > limit
            out["messages"] = list(reversed(rows[:limit]))
            return out
        after = after or 0
        rows = list(base.filter(seq__gt=after).order_by("seq")[: limit + 1])
        out["has_more"] = len(rows) > limit
        out["messages"] = rows[:limit]
        if since_rev is not None:
            changes = list(base.filter(seq__lte=after, rev__gt=since_rev).order_by("rev")[:101])
            if len(changes) > 100:
                changes = changes[:100]
                out["rev"] = changes[-1].rev
            out["changes"] = changes
        return out

    def message(self, conversation_id: str, seq: int) -> tuple[Member, Message]:
        member = self.membership(conversation_id)
        msg = Message.objects.filter(conversation_id=member.conversation_id, seq=seq).first()
        if msg is None:
            raise not_found("Message")
        return member, msg

    def send(self, conversation_id: str, data: dict[str, Any]) -> tuple[Message, bool]:
        member = self.membership(conversation_id)
        conv = member.conversation
        attachment_ids = data.get("attachments") or []
        if not isinstance(attachment_ids, list) or not all(isinstance(a, str) for a in attachment_ids):
            raise invalid("attachments", "attachments is a list of attachment IDs.")
        text = self._text(data.get("text"), required=not attachment_ids)
        client_id = data.get("client_id")
        if client_id is not None and (not isinstance(client_id, str) or not client_id or len(client_id) > 64):
            raise invalid("client_id", "client_id is a string of at most 64 characters.")
        reply_to = data.get("reply_to")
        if reply_to is not None and (not isinstance(reply_to, int) or isinstance(reply_to, bool) or reply_to < 1):
            raise invalid("reply_to", "reply_to is the seq of a message in this conversation.")
        metadata = self._metadata(data.get("metadata"))
        mentions = self._user_ids(data.get("mentions", []), "mentions") if data.get("mentions") else []
        self.allow("send", conv)
        if client_id:
            existing = Message.objects.filter(conversation_id=conv.pk, sender_id=self.user_id, client_id=client_id).first()
            if existing is not None:
                return existing, False
        if conv.type == "direct":
            other = Member.objects.filter(conversation=conv).exclude(user_id=self.user_id).values_list("user_id", flat=True).first()
            if other and Block.objects.filter(Q(user_id=self.user_id, blocked_id=other) | Q(user_id=other, blocked_id=self.user_id)).exists():
                raise forbidden("You can't message this person.")
        try:
            with transaction.atomic():
                now = timezone.now()
                rev, seq = self._bump(conv.pk, message=True, at=now)
                if client_id:
                    existing = Message.objects.filter(conversation_id=conv.pk, sender_id=self.user_id, client_id=client_id).first()
                    if existing is not None:
                        raise _Replay(existing)
                if reply_to is not None and reply_to >= seq:
                    raise invalid("reply_to", "reply_to is the seq of an earlier message.")
                msg = Message.objects.create(
                    conversation_id=conv.pk, seq=seq, rev=rev, sender_id=self.user_id, kind="text", text=text,
                    metadata=metadata, reply_to_seq=reply_to, client_id=client_id or None, created_at=now,
                )
                if attachment_ids:
                    n = Attachment.objects.filter(
                        pk__in=attachment_ids, conversation_id=conv.pk, uploader_id=self.user_id, message__isnull=True
                    ).update(message=msg)
                    if n != len(set(attachment_ids)):
                        raise invalid("attachments", "Unknown or already used attachment.")
                if mentions:
                    valid = set(
                        Member.objects.filter(conversation=conv, user_id__in=mentions, left_at__isnull=True).values_list("user_id", flat=True)
                    )
                    Mention.objects.bulk_create([Mention(message=msg, user_id=u) for u in mentions if u in valid])
                Member.objects.filter(pk=member.pk, last_read_seq__lt=seq).update(last_read_seq=seq)
                outbox.enqueue(conversation_channel(conv.pk), "message", {"seq": seq, "from": self.user_id, "rev": rev})
                self._hint_members(conv.pk, "conversation", {"id": conv.pk, "rev": rev})
            return msg, True
        except _Replay as replay:
            return replay.message, False
        except IntegrityError:
            if client_id:
                existing = Message.objects.filter(conversation_id=conv.pk, sender_id=self.user_id, client_id=client_id).first()
                if existing is not None:
                    return existing, False
            raise

    def system_message(self, conversation_id: str, text: str, metadata: dict[str, Any] | None = None) -> Message:
        """Stores a system message (no sender, never unread). For your own code."""
        conv = Conversation.objects.get(pk=conversation_id)
        with transaction.atomic():
            now = timezone.now()
            rev, seq = self._bump(conv.pk, message=True, at=now)
            msg = Message.objects.create(conversation_id=conv.pk, seq=seq, rev=rev, sender_id=None, kind="system",
                                         text=self._text(text), metadata=metadata, created_at=now)
            outbox.enqueue(conversation_channel(conv.pk), "message", {"seq": seq, "from": None, "rev": rev})
            self._hint_members(conv.pk, "conversation", {"id": conv.pk, "rev": rev})
        return msg

    def edit(self, conversation_id: str, seq: int, data: dict[str, Any]) -> Message:
        member, msg = self.message(conversation_id, seq)
        if msg.kind != "text" or msg.sender_id != self.user_id:
            raise forbidden("Only the sender can edit a message.")
        if msg.deleted_at is not None:
            raise ChatError("conflict", "This message was deleted.")
        text = self._text(data.get("text"), required=not msg.attachments.exists())
        metadata = self._metadata(data["metadata"]) if "metadata" in data else msg.metadata
        self.allow("edit", member.conversation, msg)
        with transaction.atomic():
            rev, _ = self._bump(msg.conversation_id)
            n = Message.objects.filter(pk=msg.pk, deleted_at__isnull=True).update(
                text=text, metadata=metadata, edited_at=timezone.now(), rev=rev
            )
            if n == 0:
                raise ChatError("conflict", "This message was deleted.")
            outbox.enqueue(conversation_channel(msg.conversation_id), "message.updated", {"seq": msg.seq, "rev": rev})
        msg.refresh_from_db()
        return msg

    def delete(self, conversation_id: str, seq: int) -> Message:
        member, msg = self.message(conversation_id, seq)
        if msg.sender_id != self.user_id and member.role not in MANAGERS:
            raise forbidden("Only the sender or an admin can delete a message.")
        if msg.deleted_at is not None:
            return msg
        self.allow("delete", member.conversation, msg)
        files = list(Attachment.objects.filter(message=msg))
        with transaction.atomic():
            rev, _ = self._bump(msg.conversation_id)
            n = Message.objects.filter(pk=msg.pk, deleted_at__isnull=True).update(
                text="", metadata=None, deleted_at=timezone.now(), rev=rev
            )
            if n:
                Reaction.objects.filter(message=msg).delete()
                Mention.objects.filter(message=msg).delete()
                Attachment.objects.filter(message=msg).delete()
                outbox.enqueue(conversation_channel(msg.conversation_id), "message.deleted", {"seq": msg.seq, "rev": rev})
        if files:
            transaction.on_commit(lambda: _delete_files(files))
        msg.refresh_from_db()
        return msg

    def react(self, conversation_id: str, seq: int, emoji: Any, add: bool = True) -> Message:
        if not isinstance(emoji, str) or not emoji.strip() or len(emoji) > 32:
            raise invalid("emoji", "emoji is required (at most 32 characters).")
        member, msg = self.message(conversation_id, seq)
        if msg.deleted_at is not None:
            if add:
                raise ChatError("conflict", "This message was deleted.")
            return msg
        self.allow("react", member.conversation, msg)
        exists = Reaction.objects.filter(message=msg, user_id=self.user_id, emoji=emoji).exists()
        if exists == add:
            return msg
        try:
            with transaction.atomic():
                rev, _ = self._bump(msg.conversation_id)
                if add:
                    Reaction.objects.create(message=msg, user_id=self.user_id, emoji=emoji)
                else:
                    if not Reaction.objects.filter(message=msg, user_id=self.user_id, emoji=emoji).delete()[0]:
                        raise _Replay(msg)
                Message.objects.filter(pk=msg.pk).update(rev=rev)
                outbox.enqueue(conversation_channel(msg.conversation_id), "reaction", {"seq": msg.seq, "rev": rev})
        except (IntegrityError, _Replay):
            pass  # someone (this user, in another tab) got there first
        msg.refresh_from_db()
        return msg

    def read(self, conversation_id: str, seq: Any) -> tuple[int, int]:
        if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
            raise invalid("seq", "seq is a message seq.")
        member = self.membership(conversation_id)
        conv = member.conversation
        self.allow("read", conv)
        seq = min(seq, conv.last_seq)
        with transaction.atomic():
            moved = Member.objects.filter(pk=member.pk, last_read_seq__lt=seq).update(last_read_seq=seq)
            if moved:
                outbox.enqueue(conversation_channel(conv.pk), "read", {"user": self.user_id, "seq": seq})
                outbox.enqueue(user_channel(self.user_id), "conversation", {"id": conv.pk, "rev": conv.rev})
        fresh = self.get_conversation(conv.pk)
        return fresh.last_read_seq, fresh.unread_count

    def search(self, conversation_id: str, q: Any, limit: int = 50) -> list[Message]:
        if not isinstance(q, str) or len(q.strip()) < 2:
            raise invalid("q", "q has at least 2 characters.")
        member = self.membership(conversation_id)
        self.allow("view", member.conversation)
        return list(
            Message.objects.filter(conversation_id=member.conversation_id, deleted_at__isnull=True, text__icontains=q.strip())
            .order_by("-seq")[: max(1, min(100, limit))]
        )

    def typing(self, conversation_id: str, step: Any = None, socket_id: str | None = None) -> None:
        member = self.membership(conversation_id)
        self.allow("send", member.conversation)
        from ..conf import get_settings

        if not get_settings().active:
            return
        payload: dict[str, Any] = {"from": self.user_id}
        if isinstance(step, str) and 0 < len(step) <= 32:
            payload["step"] = step
        from ..client import get_client

        try:
            get_client().trigger(conversation_channel(member.conversation_id), "typing", payload, socket_id=socket_id)
        except Exception:  # noqa: BLE001  typing is best effort
            outbox.logger.warning("hibira chat: typing hint failed", exc_info=True)

    # -- attachments ---------------------------------------------------

    def upload(self, conversation_id: str, upload: Any) -> Attachment:
        member = self.membership(conversation_id)
        self.allow("upload", member.conversation)
        if upload is None:
            raise invalid("file", "Send the file as multipart/form-data field \"file\".")
        if upload.size > self.settings.max_upload_bytes:
            raise ChatError("too_large", f"Files may be at most {self.settings.max_upload_bytes} bytes.")
        import mimetypes
        import os

        name = os.path.basename(upload.name or "file")[:200] or "file"
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if self.settings.allowed_upload_types and mime not in self.settings.allowed_upload_types:
            raise invalid("file", "This file type is not allowed.")
        from django.core.files.storage import storages

        from .ulid import new_ulid

        storage = storages[self.settings.storage]
        aid = new_ulid()
        path = storage.save(f"{self.settings.upload_path}/{member.conversation_id}/{aid}/{name}", upload)
        return Attachment.objects.create(
            id=aid, conversation_id=member.conversation_id, uploader_id=self.user_id, disk=self.settings.storage,
            path=path, name=name, mime=mime, size=upload.size,
        )

    def attachment(self, attachment_id: str) -> Attachment:
        att = Attachment.objects.select_related("conversation").filter(pk=str(attachment_id)).first()
        if att is None or not self.is_member(att.conversation_id):
            raise not_found("Attachment")
        if att.message_id is None and att.uploader_id != self.user_id:
            raise not_found("Attachment")
        self.allow("download", att.conversation)
        return att


def _delete_files(files: list[Attachment]) -> None:
    from django.core.files.storage import storages

    for att in files:
        try:
            storages[att.disk].delete(att.path)
        except Exception:  # noqa: BLE001
            outbox.logger.warning("hibira chat: could not delete attachment file %s", att.pk)
