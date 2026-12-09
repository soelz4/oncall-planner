import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from app.auth import ADMIN_USERNAME


class Command(BaseCommand):
    help = "Ensure the local administrator exists with the configured password."

    def handle(self, *args, **options):
        password = os.getenv("ONCALL_ADMIN_PASSWORD")
        if not password:
            raise CommandError("Set ONCALL_ADMIN_PASSWORD before creating the administrator.")

        user, created = get_user_model().objects.get_or_create(
            username=ADMIN_USERNAME,
            defaults={"is_superuser": True, "is_staff": True},
        )
        if not created and user.is_active and user.is_staff and user.is_superuser and user.check_password(password):
            return
        user.is_active = user.is_staff = user.is_superuser = True
        user.set_password(password)
        user.save(update_fields=["is_active", "is_staff", "is_superuser", "password"])
