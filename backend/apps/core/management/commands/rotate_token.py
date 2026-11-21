from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.core.secrets import rotate_api_token


class Command(BaseCommand):
    help = "Rotate the API token for a user."

    def add_arguments(self, parser):
        parser.add_argument(
            "--user-id",
            type=int,
            dest="user_id",
            default=None,
            help="ID of the user whose token should be rotated.",
        )

    def handle(self, *args, **options):
        User = get_user_model()
        user_id = options.get("user_id")

        if user_id is None:
            # List all users and ask the operator to supply --user-id
            users = User.objects.order_by("id")
            if not users.exists():
                raise CommandError("No users found in the database.")
            self.stdout.write("No --user-id supplied. Available users:")
            for u in users:
                self.stdout.write(f"  id={u.pk}  username={getattr(u, 'username', u.pk)}")
            raise CommandError("Please re-run with --user-id <id>.")

        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            raise CommandError(f"User with id={user_id} does not exist.")

        new_token = rotate_api_token(user)
        self.stdout.write(
            self.style.SUCCESS(f"Token rotated for user {user_id}. New token (copy now):")
        )
        self.stdout.write(new_token)
