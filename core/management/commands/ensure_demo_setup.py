import os

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand

from transactions.models import Transaction


class Command(BaseCommand):
    help = "Ensure an admin/analyst login exists and seed initial demo data when database is empty."

    def handle(self, *args, **options):
        User = get_user_model()
        username = os.getenv("DJANGO_SUPERUSER_USERNAME", "").strip()
        email = os.getenv("DJANGO_SUPERUSER_EMAIL", "admin@fraudguard.local").strip()
        password = os.getenv("DJANGO_SUPERUSER_PASSWORD", "").strip()

        if username and password and not User.objects.filter(username=username).exists():
            User.objects.create_superuser(username=username, email=email, password=password)
            self.stdout.write(self.style.SUCCESS(f"Created login user: {username}"))

        if Transaction.objects.count() == 0:
            self.stdout.write("Empty database detected — running seed_demo ...")
            call_command("seed_demo")
        else:
            self.stdout.write(f"Database ready ({Transaction.objects.count()} transactions present).")
