from django.urls import path

from . import views

app_name = "hibira_chat"

urlpatterns = [
    path("me", views.me, name="me"),
    path("auth", views.channel_auth, name="auth"),
    path("conversations", views.conversations, name="conversations"),
    path("conversations/<str:conversation>", views.conversation, name="conversation"),
    path("conversations/<str:conversation>/members", views.members, name="members"),
    path("conversations/<str:conversation>/members/<str:user>", views.member, name="member"),
    path("conversations/<str:conversation>/messages", views.messages, name="messages"),
    path("conversations/<str:conversation>/messages/<int:seq>", views.message, name="message"),
    path("conversations/<str:conversation>/messages/<int:seq>/reactions", views.reactions, name="reactions"),
    path("conversations/<str:conversation>/read", views.read, name="read"),
    path("conversations/<str:conversation>/typing", views.typing, name="typing"),
    path("conversations/<str:conversation>/search", views.search, name="search"),
    path("conversations/<str:conversation>/attachments", views.attachments, name="attachments"),
    path("attachments/<str:attachment>", views.attachment, name="attachment"),
]
