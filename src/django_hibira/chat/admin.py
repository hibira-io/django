from django.contrib import admin

# Chat rows never go to the live admin's channels: the chat keeps its own
# hint-only traffic (django_hibira.chat.outbox).

from .models import Block, Conversation, Member, Message, Moderation, Outbox


class MemberInline(admin.TabularInline):
    model = Member
    extra = 0
    fields = ("user_id", "role", "last_read_seq", "joined_at", "left_at")


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    hibira_live = False
    list_display = ("id", "type", "title", "tenant_id", "last_seq", "last_message_at")
    list_filter = ("type", "visibility")
    search_fields = ("id", "title")
    inlines = [MemberInline]
    readonly_fields = ("last_seq", "rev", "direct_key")


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    hibira_live = False
    list_display = ("conversation", "seq", "sender_id", "kind", "created_at", "deleted_at")
    list_filter = ("kind",)
    search_fields = ("conversation__id", "sender_id")
    readonly_fields = ("seq", "rev", "client_id")


@admin.register(Moderation)
class ModerationAdmin(admin.ModelAdmin):
    hibira_live = False
    list_display = ("conversation", "message", "reporter_id", "status", "created_at")
    list_filter = ("status",)


@admin.register(Block)
class BlockAdmin(admin.ModelAdmin):
    hibira_live = False
    list_display = ("user_id", "blocked_id", "created_at")


@admin.register(Outbox)
class OutboxAdmin(admin.ModelAdmin):
    hibira_live = False
    list_display = ("id", "event", "channel", "attempts", "published_at", "dead_at", "last_error")
    list_filter = ("event",)
    readonly_fields = [f.name for f in Outbox._meta.fields]
