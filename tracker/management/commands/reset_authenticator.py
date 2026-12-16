from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django_otp.plugins.otp_totp.models import TOTPDevice


class Command(BaseCommand):
    help = "Recover a locked-out account by requiring fresh TOTP enrollment."

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, **options):
        try:
            user = User.objects.get(username=options["username"])
        except User.DoesNotExist as exc:
            raise CommandError("No such account.") from exc
        answer = input(
            f"Revoke sessions and reset the authenticator for {user.username}? Type the username to confirm: "
        )
        if answer != user.username:
            raise CommandError("Reset cancelled.")
        with transaction.atomic():
            TOTPDevice.objects.filter(user=user).delete()
        self.stdout.write("Sign in with the password and pair a new authenticator.")
