"""Load currencies, countries, billers and (optionally) demo data.

    python manage.py seed_rdgcash                     # reference data only
    python manage.py seed_rdgcash --demo              # + demo customers and sample staff logins
    python manage.py seed_rdgcash --demo --history    # + 30 days of activity for the admin dashboard

FX rates below are indicative placeholders. Replace them with a live feed
(see `update_rates` in the README) before handling real money.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from django.utils import timezone

from accounts.models import AdminAction, KYCProfile
from wallet import services
from wallet.demo_data import create_history
from wallet.models import FXConfig, RateFetch
from wallet.models import Biller, Country, Currency

# code, name, symbol, decimals, units per 1 USD (indicative)
CURRENCIES = [
    ("USD", "US Dollar", "$", 2, "1"),
    ("CAD", "Canadian Dollar", "C$", 2, "1.39"),
    ("MXN", "Mexican Peso", "MX$", 2, "18.40"),
    ("BRL", "Brazilian Real", "R$", 2, "5.35"),
    ("CNY", "Chinese Yuan", "¥", 2, "7.10"),
    ("INR", "Indian Rupee", "₹", 2, "88.50"),
    ("JPY", "Japanese Yen", "¥", 0, "150"),
    ("SGD", "Singapore Dollar", "S$", 2, "1.30"),
    ("PHP", "Philippine Peso", "₱", 2, "58.50"),
    ("AED", "UAE Dirham", "AED ", 2, "3.6725"),
    ("NGN", "Nigerian Naira", "₦", 2, "1460"),
    ("KES", "Kenyan Shilling", "KSh", 2, "129.20"),
    ("GHS", "Ghanaian Cedi", "GH₵", 2, "11.20"),
    ("ZAR", "South African Rand", "R", 2, "17.40"),
    ("XOF", "West African CFA Franc", "CFA ", 0, "565"),
    ("UGX", "Ugandan Shilling", "USh", 0, "3500"),
]

# iso2, name, region, currency, dial, flag
COUNTRIES = [
    ("US", "United States", "AMERICA", "USD", "+1", "🇺🇸"),
    ("CA", "Canada", "AMERICA", "CAD", "+1", "🇨🇦"),
    ("MX", "Mexico", "AMERICA", "MXN", "+52", "🇲🇽"),
    ("BR", "Brazil", "AMERICA", "BRL", "+55", "🇧🇷"),
    ("CN", "China", "ASIA", "CNY", "+86", "🇨🇳"),
    ("IN", "India", "ASIA", "INR", "+91", "🇮🇳"),
    ("JP", "Japan", "ASIA", "JPY", "+81", "🇯🇵"),
    ("SG", "Singapore", "ASIA", "SGD", "+65", "🇸🇬"),
    ("PH", "Philippines", "ASIA", "PHP", "+63", "🇵🇭"),
    ("AE", "United Arab Emirates", "ASIA", "AED", "+971", "🇦🇪"),
    ("NG", "Nigeria", "AFRICA", "NGN", "+234", "🇳🇬"),
    ("KE", "Kenya", "AFRICA", "KES", "+254", "🇰🇪"),
    ("GH", "Ghana", "AFRICA", "GHS", "+233", "🇬🇭"),
    ("ZA", "South Africa", "AFRICA", "ZAR", "+27", "🇿🇦"),
    ("SN", "Senegal", "AFRICA", "XOF", "+221", "🇸🇳"),
    ("CI", "Côte d'Ivoire", "AFRICA", "XOF", "+225", "🇨🇮"),
    ("UG", "Uganda", "AFRICA", "UGX", "+256", "🇺🇬"),
]

# Sample billers (fictional names). country, name, category, account label
BILLERS = [
    ("US", "Metro Power & Light", "ELECTRICITY", "Account number"),
    ("US", "Liberty Mobile", "AIRTIME", "Phone number"),
    ("US", "Hudson Wholesale Supply", "SUPPLIER", "Invoice number"),
    ("CA", "Maple Hydro", "ELECTRICITY", "Account number"),
    ("MX", "Agua Central MX", "WATER", "Contract number"),
    ("BR", "Rio Fibra Internet", "INTERNET", "Customer ID"),
    ("CN", "Guangzhou Textile Trading Co.", "SUPPLIER", "Order / invoice number"),
    ("CN", "Shenzhen Electronics Market", "SUPPLIER", "Order / invoice number"),
    ("CN", "Yiwu General Goods Export", "SUPPLIER", "Order / invoice number"),
    ("IN", "Bharat Telecom", "AIRTIME", "Mobile number"),
    ("IN", "Mumbai Power Grid", "ELECTRICITY", "Consumer number"),
    ("SG", "Lion City Logistics", "SUPPLIER", "Shipment reference"),
    ("PH", "Manila Water Co.", "WATER", "Account number"),
    ("AE", "Dubai Auto Parts FZE", "SUPPLIER", "Invoice number"),
    ("NG", "Lagos Electricity Distribution", "ELECTRICITY", "Meter number"),
    ("NG", "NaijaNet Data", "AIRTIME", "Phone number"),
    ("NG", "Unity Secondary School", "SCHOOL", "Student ID"),
    ("KE", "Kenya Power Tokens", "ELECTRICITY", "Meter number"),
    ("KE", "Nairobi City Water", "WATER", "Account number"),
    ("KE", "Savannah TV", "TV", "Smartcard number"),
    ("GH", "Accra Power", "ELECTRICITY", "Meter number"),
    ("ZA", "Jozi Fibre", "INTERNET", "Account number"),
    ("SN", "Dakar Marché Central", "SHOP", "Order number"),
    ("UG", "Kampala Water", "WATER", "Account number"),
]

DEMO_USERS = [
    # username, first, last, country, phone, opening balance (home currency)
    ("john", "John", "Carter", "US", "+12025550101", "2540"),
    ("mei", "Mei", "Chen", "CN", "+8613800000001", "18000"),
    ("amina", "Amina", "Odhiambo", "KE", "+254712000001", "150000"),
    ("chidi", "Chidi", "Okafor", "NG", "+2348030000001", "2500000"),
    ("priya", "Priya", "Sharma", "IN", "+919800000001", "120000"),
]
DEMO_PASSWORD = "rdgcash-demo-2026"

# Sample staff logins (demo only: change or delete before going live).
STAFF = [
    # username, first, last, password, superuser, group
    ("admin", "Ada", "Mwangi", "rdgcash-admin-2026", True, None),
    ("compliance", "Chen", "Wei", "rdgcash-compliance-2026", False, "Compliance"),
]
COMPLIANCE_PERMS = ["view_user", "change_user", "view_kycprofile", "change_kycprofile", "view_adminaction",
                    "view_transaction", "view_wallet", "view_biller", "view_fxconfig"]


class Command(BaseCommand):
    def _bootstrap_admin(self):
        """Create/update the administrator named in RDGCASH_ADMIN_USERNAME / _PASSWORD / _EMAIL (e.g. on Vercel)."""
        import os

        from accounts.staff import create_staff

        username, password = os.environ.get("RDGCASH_ADMIN_USERNAME"), os.environ.get("RDGCASH_ADMIN_PASSWORD")
        if not (username and password):
            return
        email = os.environ.get("RDGCASH_ADMIN_EMAIL") or f"{username}@staff.rdgcash.local"
        from django.core.exceptions import ValidationError
        try:
            create_staff(username, email, password, "ADMIN")
        except ValidationError as e:
            raise SystemExit("RDGCASH_ADMIN_PASSWORD is too weak: " + " ".join(e.messages))
        self.stdout.write(f"✓ administrator login '{username}' from environment variables")

    help = "Seed RDGCASH reference data (and demo users with --demo)."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true", help="Create demo customers and sample staff logins")
        parser.add_argument("--history", action="store_true", help="Generate 30 days of demo activity")

    @transaction.atomic
    def handle(self, *args, demo=False, history=False, **opts):
        User = get_user_model()
        for code, name, sym, dec, rate in CURRENCIES:
            Currency.objects.update_or_create(code=code, defaults=dict(name=name, symbol=sym, decimals=dec, usd_rate=Decimal(rate)))
        for iso, name, region, cur, dial, flag in COUNTRIES:
            Country.objects.update_or_create(code=iso, defaults=dict(name=name, region=region, currency_id=cur, dial_code=dial, flag=flag))
        self.stdout.write(f"✓ {len(CURRENCIES)} currencies, {len(COUNTRIES)} countries")
        cfg = FXConfig.get()
        was_paused = cfg.paused
        FXConfig.objects.filter(pk=cfg.pk).update(paused=True)  # no network calls while seeding
        if not RateFetch.objects.filter(ok=True).exists():
            RateFetch.objects.create(provider="seed", ok=True, currencies_updated=len(CURRENCIES),
                                     provider_timestamp=timezone.now())

        for i, (iso, name, cat, label) in enumerate(BILLERS, start=1):
            country = Country.objects.get(code=iso)
            username = f"biller{i:03d}"
            owner, created = User.objects.get_or_create(
                username=username,
                defaults=dict(email=f"{username}@billers.rdgcash.local", phone=f"+999{i:08d}", country=country,
                              is_merchant=True, business_name=name),
            )
            if created:
                owner.set_unusable_password()
                owner.save()
            services.ensure_wallet(owner, country.currency)
            KYCProfile.objects.update_or_create(user=owner, defaults=dict(
                status="VERIFIED", legal_name=name, nationality=country, reviewed_at=timezone.now()))
            Biller.objects.update_or_create(name=name, country=country,
                                            defaults=dict(category=cat, owner=owner, account_label=label))
        self.stdout.write(f"✓ {len(BILLERS)} billers")

        if demo:
            for username, first, last, iso, phone, opening in DEMO_USERS:
                country = Country.objects.get(code=iso)
                user, created = User.objects.get_or_create(
                    username=username,
                    defaults=dict(first_name=first, last_name=last, email=f"{username}@demo.rdgcash.local",
                                  phone=phone, country=country),
                )
                KYCProfile.objects.update_or_create(user=user, defaults=dict(
                    status="VERIFIED", legal_name=f"{first} {last}", nationality=country, reviewed_at=timezone.now()))
                if created:
                    user.set_password(DEMO_PASSWORD)
                    user.save()
                    wallet = services.ensure_wallet(user, country.currency)
                    services.deposit(user, wallet, Decimal(opening), "DEMO")
            self.stdout.write(f"✓ demo users: {', '.join(u[0] for u in DEMO_USERS)} (password: {DEMO_PASSWORD})")

            import os

            from accounts.staff import create_staff

            if os.environ.get("RDGCASH_DEMO_STAFF", "0" if os.environ.get("RDGCASH_MODE") == "production" else "1") == "1":
                for username, first, last, pw, sup, grp in STAFF:
                    if not User.objects.filter(username=username).exists():
                        create_staff(username, f"{username}@staff.rdgcash.local", pw, "ADMIN" if sup else "COMPLIANCE",
                                     first, last, validate=False)
                self.stdout.write("✓ demo staff logins at /staff/: admin / rdgcash-admin-2026 (administrator), "
                                  "compliance / rdgcash-compliance-2026 (KYC and customers only)")
            else:  # public demo staff logins turned off: make sure they cannot sign in
                User.objects.filter(username__in=[s[0] for s in STAFF]).update(is_active=False)

        self._bootstrap_admin()

        if history:
            n = create_history(self.stdout)
            self.stdout.write(f"✓ {n} demo transactions over the last 30 days, KYC queue and rate history" if n
                              else "✓ demo history already present (kept as is)")

        FXConfig.objects.filter(pk=cfg.pk).update(paused=was_paused)
