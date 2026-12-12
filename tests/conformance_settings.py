"""Settings for running the cross-framework conformance suite against a live
server (CI job "conformance"). CHAT_DB = sqlite | postgres | mysql."""

import os

from tests.settings import *  # noqa: F401,F403
from tests.settings import HIBIRA, INSTALLED_APPS

DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
INSTALLED_APPS = [*INSTALLED_APPS, "tests.chatapp"]

db = os.environ.get("CHAT_DB", "sqlite")
if db == "postgres":
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql", "NAME": os.environ.get("DB_NAME", "chat"),
        "USER": os.environ.get("DB_USER", "postgres"), "PASSWORD": os.environ.get("DB_PASSWORD", "postgres"),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"), "PORT": os.environ.get("DB_PORT", "5432"),
    }}
elif db == "mysql":
    try:
        import MySQLdb  # noqa: F401
    except ImportError:  # PyMySQL stands in for mysqlclient
        import pymysql

        pymysql.install_as_MySQLdb()
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.mysql", "NAME": os.environ.get("DB_NAME", "chat"),
        "USER": os.environ.get("DB_USER", "root"), "PASSWORD": os.environ.get("DB_PASSWORD", "root"),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"), "PORT": os.environ.get("DB_PORT", "3306"),
        "OPTIONS": {"charset": "utf8mb4"},
    }}
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.sqlite3", "NAME": os.environ.get("DB_NAME", "/tmp/hibira-chat.sqlite3"),
        "OPTIONS": {"timeout": 30, "transaction_mode": "IMMEDIATE"},
    }}

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
HIBIRA = {
    **{k: v for k, v in HIBIRA.items() if k != "AUTHORIZE_CHANNEL"},
    "ENABLED": False,
    "CHAT": {
        "AUTHENTICATORS": ["tests.chatapp.auth.bearer", "django_hibira.chat.auth.session"],
        "TENANT": "tests.chatapp.auth.tenant",
    },
}
