from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """RDGCASH customer. Recipients can be found by username, email or phone."""

    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=20, unique=True, help_text="International format, e.g. +254712345678")
    country = models.ForeignKey("wallet.Country", on_delete=models.PROTECT, related_name="users")
    is_merchant = models.BooleanField(default=False, help_text="Business / supplier account that can receive payments")
    business_name = models.CharField(max_length=80, blank=True)
    accepted_terms_at = models.DateTimeField(null=True, blank=True)
    is_frozen = models.BooleanField(default=False, help_text="Frozen accounts can sign in and receive, but cannot move money out.")
    frozen_reason = models.CharField(max_length=200, blank=True)

    REQUIRED_FIELDS = ["email", "phone", "country"]

    @property
    def display_name(self):
        return self.business_name or self.get_full_name() or self.username

    @property
    def region(self):
        return self.country.region

    @property
    def kyc_status(self):
        kyc = getattr(self, "kyc", None)
        return kyc.status if kyc else "UNVERIFIED"

    @property
    def is_verified(self):
        return self.kyc_status == "VERIFIED"

    @property
    def primary_wallet(self):
        return self.wallets.filter(is_primary=True).select_related("currency").first()

    def __str__(self):
        return self.display_name


def _kyc_path(instance, filename):
    import os, secrets
    ext = os.path.splitext(filename)[1].lower()
    return f"kyc/{instance.user_id}/{secrets.token_hex(8)}{ext}"


class KYCProfile(models.Model):
    """Identity verification (KYC) for people, plus business details (KYB) for merchants.

    Files are stored under PRIVATE_MEDIA_ROOT and are only served to staff
    through accounts.views.kyc_file — never through a public MEDIA_URL.
    """

    class Status(models.TextChoices):
        UNVERIFIED = "UNVERIFIED", "Not started"
        PENDING = "PENDING", "Under review"
        VERIFIED = "VERIFIED", "Verified"
        REJECTED = "REJECTED", "Needs attention"

    class IdType(models.TextChoices):
        PASSPORT = "PASSPORT", "Passport"
        NATIONAL_ID = "NATIONAL_ID", "National ID card"
        DRIVING_LICENCE = "DRIVING_LICENCE", "Driving licence"
        RESIDENCE_PERMIT = "RESIDENCE_PERMIT", "Residence permit"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="kyc")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.UNVERIFIED)

    legal_name = models.CharField(max_length=120, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    nationality = models.ForeignKey("wallet.Country", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    address_line = models.CharField(max_length=200, blank=True)
    city = models.CharField(max_length=80, blank=True)
    occupation = models.CharField(max_length=80, blank=True)
    source_of_funds = models.CharField(max_length=80, blank=True)

    id_type = models.CharField(max_length=20, choices=IdType.choices, blank=True)
    id_number = models.CharField(max_length=40, blank=True)
    id_expiry = models.DateField(null=True, blank=True)
    id_front = models.FileField(upload_to=_kyc_path, blank=True)
    id_back = models.FileField(upload_to=_kyc_path, blank=True)
    selfie = models.FileField(upload_to=_kyc_path, blank=True)

    # Business accounts (KYB)
    business_registration_number = models.CharField(max_length=60, blank=True)
    business_document = models.FileField(upload_to=_kyc_path, blank=True)

    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    rejection_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        verbose_name = "KYC profile"

    def __str__(self):
        return f"KYC {self.user} [{self.status}]"

    @property
    def is_verified(self):
        return self.status == self.Status.VERIFIED


class AdminAction(models.Model):
    """Audit trail of every staff action taken in the dashboard."""

    staff = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=40)
    target = models.CharField(max_length=120)
    detail = models.CharField(max_length=300, blank=True)
    at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.staff} {self.action} {self.target}"


class StoredFile(models.Model):
    """File contents kept in the database (see accounts.dbstorage)."""

    name = models.CharField(max_length=255, unique=True)
    content = models.BinaryField()
    size = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name
