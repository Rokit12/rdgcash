import secrets
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class Region(models.TextChoices):
    AMERICA = "AMERICA", "America"
    ASIA = "ASIA", "Asia"
    AFRICA = "AFRICA", "Africa"


class Currency(models.Model):
    """A currency and its rate against USD (units of this currency per 1 USD)."""

    code = models.CharField(max_length=3, primary_key=True)
    name = models.CharField(max_length=64)
    symbol = models.CharField(max_length=8)
    decimals = models.PositiveSmallIntegerField(default=2)
    usd_rate = models.DecimalField(
        max_digits=20, decimal_places=8, validators=[MinValueValidator(Decimal("0.00000001"))],
        help_text="How many units of this currency equal 1 USD.",
    )
    updated_at = models.DateTimeField(auto_now=True)
    rate_updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name_plural = "currencies"
        ordering = ["code"]

    def __str__(self):
        return self.code

    def quantize(self, amount: Decimal) -> Decimal:
        exp = Decimal(1).scaleb(-self.decimals)  # 0.01 for 2 decimals, 1 for 0
        return Decimal(amount).quantize(exp)


class Country(models.Model):
    code = models.CharField(max_length=2, primary_key=True, help_text="ISO 3166-1 alpha-2")
    name = models.CharField(max_length=64)
    region = models.CharField(max_length=10, choices=Region.choices)
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="countries")
    dial_code = models.CharField(max_length=6)
    flag = models.CharField(max_length=8, blank=True)

    class Meta:
        verbose_name_plural = "countries"
        ordering = ["region", "name"]

    def __str__(self):
        return f"{self.flag} {self.name}".strip()


class Wallet(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="wallets")
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)
    balance = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "currency"], name="one_wallet_per_currency"),
            models.CheckConstraint(condition=models.Q(balance__gte=0), name="wallet_balance_non_negative"),
        ]
        ordering = ["-is_primary", "currency_id"]

    def __str__(self):
        return f"{self.user} · {self.currency_id} {self.balance}"


def _reference():
    return "RDG" + secrets.token_hex(5).upper()


class Transaction(models.Model):
    class Kind(models.TextChoices):
        TRANSFER = "TRANSFER", "Transfer"
        BILL_PAYMENT = "BILL", "Bill payment"
        MERCHANT_PAYMENT = "MERCHANT", "Merchant / supplier payment"
        REQUEST_PAYMENT = "REQUEST", "Payment request"
        DEPOSIT = "DEPOSIT", "Add money"
        WITHDRAWAL = "WITHDRAWAL", "Withdrawal"

    class Status(models.TextChoices):
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"
        REVERSED = "REVERSED", "Reversed"

    reference = models.CharField(max_length=16, unique=True, default=_reference, editable=False)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.COMPLETED)

    sender_wallet = models.ForeignKey(Wallet, null=True, blank=True, on_delete=models.PROTECT, related_name="outgoing")
    receiver_wallet = models.ForeignKey(Wallet, null=True, blank=True, on_delete=models.PROTECT, related_name="incoming")

    amount_sent = models.DecimalField(max_digits=18, decimal_places=2)
    currency_sent = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="+")
    fee = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    amount_received = models.DecimalField(max_digits=18, decimal_places=2)
    currency_received = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="+")
    rate = models.DecimalField(max_digits=20, decimal_places=8, default=Decimal("1"))
    cross_border = models.BooleanField(default=False)
    amount_usd = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"),
                                     help_text="Amount sent in USD at the time of the transaction (for reporting).")
    fee_usd = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))

    biller = models.ForeignKey("Biller", null=True, blank=True, on_delete=models.PROTECT)
    bill_account = models.CharField(max_length=64, blank=True, help_text="Meter / account / phone number")
    channel = models.CharField(max_length=32, blank=True, help_text="Card, bank, mobile money… for deposits")
    note = models.CharField(max_length=140, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} {self.get_kind_display()} {self.amount_sent} {self.currency_sent_id}"

    @property
    def total_debited(self):
        return self.amount_sent + self.fee


class LedgerEntry(models.Model):
    """Double-entry style audit trail: every balance change is one row."""

    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT, related_name="entries")
    transaction = models.ForeignKey(Transaction, on_delete=models.PROTECT, related_name="entries")
    amount = models.DecimalField(max_digits=18, decimal_places=2, help_text="Positive = credit, negative = debit")
    balance_after = models.DecimalField(max_digits=18, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name_plural = "ledger entries"


class Biller(models.Model):
    """A utility, telco, school or supplier that can be paid from RDGCASH.

    Payments land in the settlement wallet of `owner` (a merchant account).
    """

    class Category(models.TextChoices):
        ELECTRICITY = "ELECTRICITY", "Electricity"
        WATER = "WATER", "Water"
        AIRTIME = "AIRTIME", "Airtime & data"
        INTERNET = "INTERNET", "Internet"
        TV = "TV", "TV"
        SCHOOL = "SCHOOL", "School fees"
        SUPPLIER = "SUPPLIER", "Supplier / trade"
        SHOP = "SHOP", "Shop / goods"

    name = models.CharField(max_length=80)
    category = models.CharField(max_length=12, choices=Category.choices)
    country = models.ForeignKey(Country, on_delete=models.PROTECT, related_name="billers")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="billers")
    account_label = models.CharField(max_length=40, default="Account number")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["country__region", "country__name", "name"]

    def __str__(self):
        return f"{self.name} ({self.country_id})"


class PaymentRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PAID = "PAID", "Paid"
        DECLINED = "DECLINED", "Declined"
        CANCELLED = "CANCELLED", "Cancelled"

    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="requests_made")
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="requests_received")
    amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)
    note = models.CharField(max_length=140, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    transaction = models.OneToOneField(Transaction, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.requester} → {self.payer}: {self.amount} {self.currency_id} [{self.status}]"


class FXConfig(models.Model):
    """Single row of live-FX settings, editable from the staff dashboard."""

    class Provider(models.TextChoices):
        OPEN_ER_API = "open_er_api", "open.er-api.com (free, no key; updates daily)"
        OPENEXCHANGERATES = "openexchangerates", "Open Exchange Rates (API key; hourly → every minute on paid plans)"
        EXCHANGERATE_API = "exchangerate_api", "ExchangeRate-API (API key; up to every 5 min on paid plans)"
        SIMULATED = "simulated", "Simulated market (offline development and demos only)"

    provider = models.CharField(max_length=24, choices=Provider.choices, default=Provider.OPEN_ER_API)
    refresh_seconds = models.PositiveIntegerField(default=60, help_text="How often rates are refreshed from the provider.")
    quote_lock_seconds = models.PositiveIntegerField(default=30, help_text="How long a customer's reviewed rate is guaranteed.")
    markup_percent = models.DecimalField(max_digits=5, decimal_places=3, default=Decimal("0"),
                                         help_text="FX margin applied to the mid-market rate on currency changes.")
    max_stale_minutes = models.PositiveIntegerField(default=1560, help_text="Block FX payments if rates are older than this.")
    paused = models.BooleanField(default=False, help_text="Freeze rates (stop automatic refresh).")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "FX configuration"

    def __str__(self):
        return f"FX via {self.get_provider_display()}"

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1, defaults={"provider": settings.RDGCASH_FX["PROVIDER"],
                                                           "refresh_seconds": settings.RDGCASH_FX["REFRESH_SECONDS"]})
        return obj


class RateFetch(models.Model):
    """One attempt to pull rates from the provider (for status and auditing)."""

    provider = models.CharField(max_length=24)
    ok = models.BooleanField(default=True)
    error = models.CharField(max_length=300, blank=True)
    currencies_updated = models.PositiveSmallIntegerField(default=0)
    provider_timestamp = models.DateTimeField(null=True, blank=True)
    fetched_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-fetched_at"]


class RateHistory(models.Model):
    currency = models.ForeignKey(Currency, on_delete=models.CASCADE, related_name="history")
    usd_rate = models.DecimalField(max_digits=20, decimal_places=8)
    at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["currency", "at"])]
        verbose_name_plural = "rate history"
