"""Checks the setup of customer-managed chat and creates its tables.

    manage.py hibira_chat_install
"""

from __future__ import annotations

from django.apps import apps
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.urls import NoReverseMatch, reverse


class Command(BaseCommand):
    help = "Creates the chat tables and checks settings, URLs and the Hibira connection."

    def add_arguments(self, parser):
        parser.add_argument("--no-migrate", action="store_true", help="Only check, don't run migrate.")

    def handle(self, *args, **options):
        from ....conf import get_settings
        from ...conf import get_chat_settings

        if not apps.is_installed("django_hibira.chat"):
            raise CommandError('Add "django_hibira.chat" to INSTALLED_APPS.')
        chat = get_chat_settings()
        ok = self.style.SUCCESS("ok")
        if not options["no_migrate"]:
            call_command("migrate", "hibira_chat", verbosity=0)
            self.stdout.write(f"Tables ({chat.table_prefix}*): {ok}")
        try:
            prefix = reverse("hibira_chat:me").rsplit("/me", 1)[0]
            self.stdout.write(f"Routes at {prefix}/: {ok}")
        except NoReverseMatch:
            self.stdout.write(self.style.WARNING(
                'Routes: missing. Add path("api/chat/", include("django_hibira.chat.urls")) to your urls.py.'
            ))
            prefix = None
        s = get_settings()
        if s.configured:
            self.stdout.write(f"Hibira app {s.app_id} on {s.host}: {ok}")
        else:
            self.stdout.write(self.style.WARNING(
                f"Hibira credentials: missing ({', '.join(s.missing)}). Hints stay in the outbox until they are set."
            ))
        self.stdout.write(f"Hints are published: {chat.publish}")
        self.stdout.write("")
        self.stdout.write("Next:")
        self.stdout.write("  1. Run the outbox worker: python manage.py hibira_chat_outbox")
        if prefix:
            self.stdout.write(f"  2. Point your client at {prefix} (chat-ui: createChatClient({{ baseUrl: '{prefix}' }})).")
        self.stdout.write("  3. Channel auth: POST /hibira/auth (session) or " + (f"{prefix}/auth" if prefix else "<prefix>/auth") + " (tokens).")
