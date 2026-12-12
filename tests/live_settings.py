"""Conformance settings, pointed at a real local Hibira (pusher-server in
standalone mode on 127.0.0.1:8080) for the live end-to-end check."""

import os

from tests.conformance_settings import *  # noqa: F401,F403
from tests.conformance_settings import HIBIRA

HIBIRA = {
    **HIBIRA,
    "APP_ID": os.environ.get("HIBIRA_APP_ID", "app1"),
    "KEY": os.environ.get("HIBIRA_APP_KEY", "key1"),
    "SECRET": os.environ.get("HIBIRA_APP_SECRET", "0123456789abcdef0123"),
    "HOST": "127.0.0.1",
    "PORT": int(os.environ.get("HIBIRA_PORT", "8080")),
    "USE_TLS": False,
    "ENABLED": True,
    "CHAT": {**HIBIRA["CHAT"], "PUBLISH": os.environ.get("CHAT_PUBLISH", "on_commit")},
}
