from django.apps import AppConfig


class OpsConfig(AppConfig):
    name = "ops"
    default_auto_field = "django.db.models.BigAutoField"
    verbose_name = "Xavfsizlik va server"

    def ready(self):
        from . import guard  # noqa: F401  (noto'g'ri parol signallari)
