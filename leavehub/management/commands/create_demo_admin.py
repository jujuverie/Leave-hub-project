
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create a temporary LeaveHub demo administrator"

    def handle(self, *args, **options):
        email = os.environ.get("DJANGO_SUPERUSER_EMAIL")
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD")

        if not email or not password:
            raise CommandError("Admin email and password environment variables are required.")

        User = get_user_model()

        if User.objects.filter(email=email).exists():
            self.stdout.write(self.style.WARNING(
                f"Admin user already exists: {email}"
            ))
            return

        User.objects.create_superuser(
            email=email,
            password=password,
        )

        self.stdout.write(self.style.SUCCESS(
            f"Demo admin created: {email}"
        ))
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create a temporary LeaveHub demo administrator"

    def handle(self, *args, **options):
        email = os.environ.get("DJANGO_SUPERUSER_EMAIL")
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD")

        if not email or not password:
            raise CommandError(
                "Admin email and password environment variables are required."
            )

        User = get_user_model()

        if User.objects.filter(email=email).exists():
            self.stdout.write(self.style.WARNING(
                f"Admin user already exists: {email}"
            ))
            return

        User.objects.create_superuser(
            email=email,
            password=password,
        )

        self.stdout.write(self.style.SUCCESS(
            f"Demo admin created: {email}"
        ))