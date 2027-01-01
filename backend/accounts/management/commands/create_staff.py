"""Create or update an admin-dashboard login.

    python manage.py create_staff ada --email ada@rdgcash.com --role ADMIN
    python manage.py create_staff chen --email chen@rdgcash.com --role COMPLIANCE --password 'S0me-Long-Passw0rd'

Without --password a strong password is generated and printed once.
"""
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from accounts.staff import ROLES, create_staff, generate_password


class Command(BaseCommand):
    help = "Create or update a staff login for the admin dashboard (/staff/)."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--email", required=True)
        parser.add_argument("--role", default="ADMIN", choices=list(ROLES))
        parser.add_argument("--password", help="Leave out to generate a strong one")
        parser.add_argument("--first-name", default="")
        parser.add_argument("--last-name", default="")

    def handle(self, username, email, role, password=None, first_name="", last_name="", **opts):
        generated = not password
        password = password or generate_password()
        try:
            user, created = create_staff(username, email, password, role, first_name, last_name)
        except ValidationError as e:
            raise CommandError(" ".join(e.messages))
        self.stdout.write(self.style.SUCCESS(f"{'Created' if created else 'Updated'} {role} login '{user.username}'."))
        if generated:
            self.stdout.write(f"Password (shown once): {password}")
