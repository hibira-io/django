"""Retention: published outbox rows, unattached uploads, and (only when you
ask) old messages.

    manage.py hibira_chat_prune
    manage.py hibira_chat_prune --messages-older-than 365 --type group
"""

from __future__ import annotations

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from ... import outbox
from ...models import Attachment, Message


class Command(BaseCommand):
    help = "Deletes published outbox rows, unattached uploads and, if asked, old messages."

    def add_arguments(self, parser):
        parser.add_argument("--uploads-older-than-hours", type=int, default=24)
        parser.add_argument("--messages-older-than", type=int, metavar="DAYS", help="Also delete messages older than DAYS.")
        parser.add_argument("--type", choices=["direct", "group"], help="Only messages of this conversation type.")

    def handle(self, *args, **options):
        from ...service import _delete_files

        self.stdout.write(f"outbox: {outbox.prune()} published row(s) deleted")
        cutoff = timezone.now() - timedelta(hours=options["uploads_older_than_hours"])
        stale = list(Attachment.objects.filter(message__isnull=True, created_at__lt=cutoff))
        Attachment.objects.filter(pk__in=[a.pk for a in stale]).delete()
        _delete_files(stale)
        self.stdout.write(f"uploads: {len(stale)} unattached file(s) deleted")
        days = options["messages_older_than"]
        if days:
            old = Message.objects.filter(created_at__lt=timezone.now() - timedelta(days=days))
            if options["type"]:
                old = old.filter(conversation__type=options["type"])
            files = list(Attachment.objects.filter(message__in=old))
            n, _ = old.delete()
            _delete_files(files)
            self.stdout.write(f"messages: {n} row(s) deleted (older than {days} days)")
