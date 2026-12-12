from django.apps import AppConfig


class ChatConfig(AppConfig):
    name = "django_hibira.chat"
    label = "hibira_chat"
    verbose_name = "Hibira chat"
    default_auto_field = "django.db.models.BigAutoField"
