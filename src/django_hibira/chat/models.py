"""Chat tables (spec/schema.md of hibira-io/chat-ui, v1.1).

User IDs are strings (up to 64 characters), so integer, UUID and string
primary keys all work, and no foreign key points at your user model.
"""

from __future__ import annotations

from django.db import models
from django.utils import timezone

from .conf import table_prefix
from .ulid import new_ulid

PREFIX = table_prefix()

ROLES = [("owner", "owner"), ("admin", "admin"), ("member", "member")]


class Conversation(models.Model):
    DIRECT = "direct"
    GROUP = "group"

    id = models.CharField(primary_key=True, max_length=26, default=new_ulid, editable=False)
    tenant_id = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    type = models.CharField(max_length=10, choices=[("direct", "direct"), ("group", "group")])
    direct_key = models.CharField(max_length=200, null=True, blank=True, unique=True)
    title = models.CharField(max_length=200, null=True, blank=True)
    visibility = models.CharField(max_length=10, default="private", choices=[("private", "private"), ("public", "public")])
    metadata = models.JSONField(null=True, blank=True)
    last_seq = models.BigIntegerField(default=0)
    rev = models.BigIntegerField(default=0)
    last_message_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_by = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = f"{PREFIX}conversations"

    def __str__(self) -> str:
        return self.title or f"{self.type} {self.pk}"

    @property
    def channel(self) -> str:
        return f"private-chat.{self.pk}"


class Member(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="members")
    user_id = models.CharField(max_length=64)
    role = models.CharField(max_length=10, default="member", choices=ROLES)
    last_read_seq = models.BigIntegerField(default=0)
    muted_until = models.DateTimeField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    joined_at = models.DateTimeField(default=timezone.now)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = f"{PREFIX}conversation_members"
        constraints = [models.UniqueConstraint(fields=["conversation", "user_id"], name="hibira_chat_member_unique")]
        indexes = [models.Index(fields=["user_id", "left_at"], name="hibira_chat_member_user")]

    def __str__(self) -> str:
        return f"{self.user_id} in {self.conversation_id}"


class Message(models.Model):
    TEXT = "text"
    SYSTEM = "system"

    id = models.CharField(primary_key=True, max_length=26, default=new_ulid, editable=False)
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    seq = models.BigIntegerField()
    rev = models.BigIntegerField()
    sender_id = models.CharField(max_length=64, null=True, blank=True)
    kind = models.CharField(max_length=10, default="text", choices=[("text", "text"), ("system", "system")])
    text = models.TextField(blank=True, default="")
    metadata = models.JSONField(null=True, blank=True)
    reply_to_seq = models.BigIntegerField(null=True, blank=True)
    forwarded_from = models.JSONField(null=True, blank=True)
    client_id = models.CharField(max_length=64, null=True, blank=True)
    edited_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = f"{PREFIX}messages"
        constraints = [
            models.UniqueConstraint(fields=["conversation", "seq"], name="hibira_chat_message_seq"),
            models.UniqueConstraint(fields=["conversation", "sender_id", "client_id"], name="hibira_chat_message_client"),
        ]
        indexes = [models.Index(fields=["conversation", "rev"], name="hibira_chat_message_rev")]

    def __str__(self) -> str:
        return f"#{self.seq} in {self.conversation_id}"


class Reaction(models.Model):
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="reactions")
    user_id = models.CharField(max_length=64)
    emoji = models.CharField(max_length=32)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = f"{PREFIX}reactions"
        constraints = [models.UniqueConstraint(fields=["message", "user_id", "emoji"], name="hibira_chat_reaction_unique")]


class Attachment(models.Model):
    id = models.CharField(primary_key=True, max_length=26, default=new_ulid, editable=False)
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="attachments")
    message = models.ForeignKey(Message, on_delete=models.CASCADE, null=True, blank=True, related_name="attachments")
    uploader_id = models.CharField(max_length=64)
    disk = models.CharField(max_length=64)
    path = models.CharField(max_length=500)
    name = models.CharField(max_length=255)
    mime = models.CharField(max_length=127)
    size = models.BigIntegerField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = f"{PREFIX}attachments"


class Mention(models.Model):
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="mentions")
    user_id = models.CharField(max_length=64)

    class Meta:
        db_table = f"{PREFIX}mentions"
        constraints = [models.UniqueConstraint(fields=["message", "user_id"], name="hibira_chat_mention_unique")]


class Pin(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="pins")
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="pins")
    pinned_by = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = f"{PREFIX}pins"
        constraints = [models.UniqueConstraint(fields=["conversation", "message"], name="hibira_chat_pin_unique")]


class Moderation(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="moderations")
    message = models.ForeignKey(Message, on_delete=models.SET_NULL, null=True, blank=True, related_name="moderations")
    reporter_id = models.CharField(max_length=64)
    reason = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=10, default="open", choices=[("open", "open"), ("resolved", "resolved"), ("dismissed", "dismissed")]
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = f"{PREFIX}moderations"


class Block(models.Model):
    user_id = models.CharField(max_length=64)
    blocked_id = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = f"{PREFIX}blocks"
        constraints = [models.UniqueConstraint(fields=["user_id", "blocked_id"], name="hibira_chat_block_unique")]


class Outbox(models.Model):
    """Hints waiting to be published, written in the same transaction as the
    change they describe. Payloads are hints only, never message text."""

    channel = models.CharField(max_length=200)
    event = models.CharField(max_length=64)
    payload = models.JSONField()
    attempts = models.IntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    claimed_until = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    dead_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = f"{PREFIX}outbox"
        verbose_name_plural = "outbox"
        indexes = [models.Index(fields=["published_at", "dead_at", "available_at"], name="hibira_chat_outbox_due")]

    def __str__(self) -> str:
        return f"{self.event} → {self.channel}"
