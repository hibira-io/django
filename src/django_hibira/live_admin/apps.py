from django.apps import AppConfig


class LiveAdminConfig(AppConfig):
    name = "django_hibira.live_admin"
    label = "hibira_live_admin"
    verbose_name = "Hibira live admin"

    def ready(self) -> None:
        from . import changes

        changes.connect()
