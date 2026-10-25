import getpass

import pyotp
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from shop.models import StaffUser


class Command(BaseCommand):
    help = "Create a staff login with a password and an authenticator-app secret."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--password", default="")
        parser.add_argument("--role", default=StaffUser.Role.OWNER, choices=[StaffUser.Role.OWNER, StaffUser.Role.STAFF])

    def handle(self, *args, **options):
        email = options["email"].strip().lower()
        if StaffUser.objects.filter(email=email).exists():
            raise CommandError("That staff email already exists.")
        password = options["password"] or getpass.getpass("Password: ")
        try:
            validate_password(password)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages))
        user = StaffUser.objects.create_user(email=email, password=password, role=options["role"])
        uri = pyotp.TOTP(user.totp_secret).provisioning_uri(
            name=user.email,
            issuer_name="Quality Diesel Parts",
        )
        self.stdout.write("Staff user created.")
        self.stdout.write("Add this authenticator secret to an app, then sign in with the 6-digit code.")
        self.stdout.write(f"Secret: {user.totp_secret}")
        self.stdout.write(f"Setup link: {uri}")
