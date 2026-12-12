"""On MySQL/MariaDB, compare user IDs, client IDs and emoji byte for byte.

The usual utf8mb4 collations are case-insensitive and treat most emoji as
equal, which would merge "Bob" with "bob" and 👍 with 😀 in the unique keys.
Other databases already compare these columns exactly.
"""

from django.db import migrations

from django_hibira.chat.conf import table_prefix

PREFIX = table_prefix()

COLUMNS = [
    ("conversations", "direct_key", 200, True),
    ("conversations", "tenant_id", 64, True),
    ("conversations", "created_by", 64, True),
    ("conversation_members", "user_id", 64, False),
    ("messages", "sender_id", 64, True),
    ("messages", "client_id", 64, True),
    ("reactions", "user_id", 64, False),
    ("reactions", "emoji", 32, False),
    ("mentions", "user_id", 64, False),
    ("attachments", "uploader_id", 64, False),
    ("pins", "pinned_by", 64, False),
    ("moderations", "reporter_id", 64, False),
    ("blocks", "user_id", 64, False),
    ("blocks", "blocked_id", 64, False),
]


def forwards(apps, schema_editor):
    if schema_editor.connection.vendor != "mysql":
        return
    qn = schema_editor.quote_name
    for table, column, length, null in COLUMNS:
        schema_editor.execute(
            f"ALTER TABLE {qn(PREFIX + table)} MODIFY {qn(column)} varchar({length}) "
            f"CHARACTER SET utf8mb4 COLLATE utf8mb4_bin {'NULL' if null else 'NOT NULL'}"
        )


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("hibira_chat", "0001_initial")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
