"""Publishes the chat's outbox hints to Hibira.

    manage.py hibira_chat_outbox            # run until stopped (a worker)
    manage.py hibira_chat_outbox --once     # one pass (cron, tests)
    manage.py hibira_chat_outbox --status   # pending / due / dead counts
    manage.py hibira_chat_outbox --retry-dead
    manage.py hibira_chat_outbox --prune    # drop published rows older than OUTBOX_KEEP_HOURS
"""

from __future__ import annotations

import json
import signal
import time

from django.core.management.base import BaseCommand, CommandError

from ... import outbox


class Command(BaseCommand):
    help = "Publishes customer-managed chat hints from the outbox to Hibira."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="One pass, then exit.")
        parser.add_argument("--batch", type=int, default=100, help="Rows per pass (default 100).")
        parser.add_argument("--sleep", type=float, default=1.0, help="Seconds to wait when nothing is due (default 1).")
        parser.add_argument("--status", action="store_true", help="Print counts as JSON and exit.")
        parser.add_argument("--retry-dead", action="store_true", help="Queue dead rows again and exit.")
        parser.add_argument("--prune", action="store_true", help="Delete old published rows and exit.")

    def handle(self, *args, **options):
        if options["status"]:
            self.stdout.write(json.dumps(outbox.status()))
            return
        if options["retry_dead"]:
            self.stdout.write(f"{outbox.retry_dead()} dead row(s) queued again.")
            return
        if options["prune"]:
            self.stdout.write(f"{outbox.prune()} published row(s) deleted.")
            return
        from ....conf import get_settings

        s = get_settings()
        if not s.configured:
            raise CommandError(f"Hibira is not configured: set {', '.join(s.missing)}.")
        from ....client import get_client

        client = get_client()
        stop = {"now": False}

        def _stop(*_):
            stop["now"] = True

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
        while True:
            ok, failed = outbox.publish(limit=options["batch"], client=client)
            if ok or failed:
                self.stdout.write(f"published {ok}, failed {failed}")
            if options["once"] or stop["now"]:
                return
            if not ok and not failed:
                time.sleep(options["sleep"])
