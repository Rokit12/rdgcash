"""Creating and managing staff (admin dashboard) logins."""
import secrets
import string

from django.contrib.auth.models import Group, Permission
from django.contrib.auth.password_validation import validate_password
from django.db import transaction

from wallet.models import Country

from .models import User

ROLES = {
    "ADMIN": "Administrator: full access",
    "COMPLIANCE": "Compliance: KYC review and customers",
    "VIEWER": "Viewer: read-only",
}
COMPLIANCE_PERMS = ["view_user", "change_user", "view_kycprofile", "change_kycprofile", "view_adminaction",
                    "view_transaction", "view_wallet", "view_biller", "view_fxconfig"]


def compliance_group():
    g, _ = Group.objects.get_or_create(name="Compliance")
    g.permissions.set(Permission.objects.filter(codename__in=COMPLIANCE_PERMS))
    return g


def role_of(user):
    if user.is_superuser:
        return "ADMIN"
    if user.groups.filter(name="Compliance").exists():
        return "COMPLIANCE"
    return "VIEWER"


def generate_password(length=16):
    alphabet = string.ascii_letters + string.digits + "-_!@#%"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.isdigit() for c in pw) and any(c.isupper() for c in pw) and any(c.islower() for c in pw):
            return pw


def _unique_staff_phone():
    while True:
        phone = "+1999" + "".join(secrets.choice(string.digits) for _ in range(8))
        if not User.objects.filter(phone=phone).exists():
            return phone


def set_role(user, role):
    user.is_staff = True
    user.is_superuser = role == "ADMIN"
    user.save(update_fields=["is_staff", "is_superuser"])
    group = compliance_group()
    if role == "COMPLIANCE":
        user.groups.add(group)
    else:
        user.groups.remove(group)


@transaction.atomic
def create_staff(username, email, password, role="ADMIN", first_name="", last_name="", validate=True):
    """Create (or update) a staff login. Returns (user, created)."""
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    user = User.objects.filter(username__iexact=username).first()
    created = user is None
    if created:
        country = Country.objects.filter(code="US").first() or Country.objects.first()
        user = User(username=username, email=email, first_name=first_name, last_name=last_name,
                    phone=_unique_staff_phone(), country=country)
    else:
        user.email = email or user.email
        user.first_name = first_name or user.first_name
        user.last_name = last_name or user.last_name
    if validate:
        validate_password(password, user)
    user.set_password(password)
    user.is_active = True
    user.save()
    set_role(user, role)
    return user, created
