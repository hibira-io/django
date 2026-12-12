from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

USERS = [("alice", "Alice Chen"), ("bob", "Bob Ito"), ("carol", "Carol Diaz"), ("tina", "Tina Park")]


class Command(BaseCommand):
    help = "Creates the conformance suite's users and prints CHAT_TOKEN_* lines."

    def handle(self, *args, **options):
        model = get_user_model()
        for username, name in USERS:
            first, last = name.split(" ")
            model.objects.update_or_create(username=username, defaults={"first_name": first, "last_name": last})
        for letter, (username, _) in zip("ABCT", USERS):
            self.stdout.write(f"CHAT_TOKEN_{letter}=test-{username}")
