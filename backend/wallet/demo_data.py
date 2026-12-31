"""30 days of believable demo activity for the admin dashboard.

Only used by `seed_rdgcash --demo --history`. It creates extra demo
customers (the five named demo logins keep their clean balances), pushes
real transfers through `services` so the ledger is consistent, then
back-dates them across the last 30 days.
"""
import random
import struct
import zlib
from datetime import timedelta
from decimal import Decimal

from django.core.files.base import ContentFile
from django.utils import timezone

from accounts.models import AdminAction, KYCProfile, User

from . import services
from .models import Biller, Country, Currency, LedgerEntry, PaymentRequest, RateHistory, Transaction

RNG = random.Random(2026)

CUSTOMERS = [
    ("US", "Marcus", "Reed"), ("US", "Elena", "Garcia"), ("US", "Tunde", "Bakare"), ("CA", "Sophie", "Tremblay"),
    ("MX", "Diego", "Hernández"), ("BR", "Lucas", "Silva"), ("CN", "Li", "Na"), ("CN", "Zhang", "Wei"),
    ("IN", "Arjun", "Patel"), ("SG", "Rachel", "Tan"), ("AE", "Omar", "Haddad"), ("PH", "Maria", "Santos"),
    ("NG", "Ngozi", "Eze"), ("NG", "Emeka", "Obi"), ("KE", "Wanjiru", "Kamau"), ("KE", "Otieno", "Ouma"),
    ("GH", "Kwame", "Asante"), ("GH", "Ama", "Owusu"), ("ZA", "Thabo", "Nkosi"), ("SN", "Aminata", "Diop"),
    ("CI", "Koffi", "Yao"), ("UG", "Grace", "Nakato"),
]
BUSINESSES = [("KE", "Mombasa Traders Ltd"), ("NG", "Lagos Fabrics Co."), ("GH", "Kumasi Electronics"),
              ("US", "Bronx Africa Market")]
PENDING = [("NG", "Chiamaka", "Nwosu", "NATIONAL_ID"), ("KE", "Brian", "Kiprop", "PASSPORT"),
           ("IN", "Sanjay", "Rao", "DRIVING_LICENCE"), ("GH", "Efua", "Mensah", "PASSPORT"),
           ("US", "Jasmine", "Cole", "DRIVING_LICENCE")]

# (from region, to region, weight, typical USD size)
CORRIDORS = [("AMERICA", "AFRICA", 30, 220), ("AMERICA", "ASIA", 12, 260), ("AFRICA", "ASIA", 16, 900),
             ("ASIA", "AFRICA", 8, 400), ("AFRICA", "AFRICA", 14, 90), ("AMERICA", "AMERICA", 6, 120),
             ("ASIA", "ASIA", 5, 300), ("AFRICA", "AMERICA", 4, 150), ("ASIA", "AMERICA", 3, 350)]


def _png(w, h, bg, fg, label_rows=4):
    """A tiny ID-card-like PNG without needing Pillow."""
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            c = bg
            if 12 <= x < w * 0.33 and 14 <= y < h - 14:
                c = fg  # photo box
            for i in range(label_rows):
                ly = 22 + i * (h - 40) // label_rows
                if w * 0.4 <= x < w * (0.9 - 0.1 * (i % 2)) and ly <= y < ly + 6:
                    c = (200, 208, 222)
            row += bytes(c)
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", raw) + chunk(b"IEND", b"")


def _make_user(iso, first, last, username, business=""):
    country = Country.objects.get(code=iso)
    u, created = User.objects.get_or_create(username=username, defaults=dict(
        first_name=first, last_name=last, email=f"{username}@demo.rdgcash.local", country=country,
        phone=f"{country.dial_code}7{RNG.randint(10**7, 10**8 - 1)}", is_merchant=bool(business), business_name=business,
        accepted_terms_at=timezone.now()))
    if created:
        u.set_password("rdgcash-demo-2026")
        u.date_joined = timezone.now() - timedelta(days=RNG.randint(3, 120))
        u.save()
    services.ensure_wallet(u, country.currency)
    return u, created


def _backdate(txn, when):
    Transaction.objects.filter(pk=txn.pk).update(created_at=when)
    LedgerEntry.objects.filter(transaction=txn).update(created_at=when)


def create_history(stdout=None):
    if Transaction.objects.filter(note__startswith="[demo]").exists():
        return 0
    now = timezone.now()
    staff = User.objects.filter(is_superuser=True).first()
    compliance = User.objects.filter(username="compliance").first() or staff

    people = []
    for iso, first, last in CUSTOMERS:
        u, _ = _make_user(iso, first, last, f"{first}.{last}".lower().replace("á", "a").replace("é", "e"))
        KYCProfile.objects.update_or_create(user=u, defaults=dict(
            status="VERIFIED", legal_name=f"{first} {last}", nationality=u.country,
            submitted_at=u.date_joined + timedelta(hours=1), reviewed_at=u.date_joined + timedelta(hours=9),
            reviewed_by=compliance))
        people.append(u)
    for iso, name in BUSINESSES:
        u, _ = _make_user(iso, "", "", name.lower().replace(" ", "").replace(".", "")[:24], business=name)
        KYCProfile.objects.update_or_create(user=u, defaults=dict(
            status="VERIFIED", legal_name=name, nationality=u.country, reviewed_at=u.date_joined, reviewed_by=compliance))
        people.append(u)

    # Opening balances (generous, so 30 days of activity never runs dry)
    for u in people:
        w = u.primary_wallet
        services.deposit(u, w, w.currency.quantize(Decimal(RNG.randint(6000, 9000)) * w.currency.usd_rate * Decimal("0.99")),
                         RNG.choice(["BANK", "CARD", "MPESA", "ACH"]))
        _backdate(Transaction.objects.latest("id"), now - timedelta(days=30, hours=RNG.randint(2, 20)))

    by_region = {}
    for u in people:
        by_region.setdefault(u.region, []).append(u)
    billers = list(Biller.objects.select_related("country", "owner"))
    weights = [c[2] for c in CORRIDORS]
    n = 0
    notes = ["Family support", "School fees", "Stock order", "Rent", "Invoice", "Medical bills", "Birthday gift",
             "Supplier deposit", "Shipping", "Salary"]
    for day in range(29, -1, -1):
        per_day = int(6 + (30 - day) * 0.35 + RNG.randint(0, 5))  # growing trend
        for _ in range(per_day):
            when = now - timedelta(days=day, hours=RNG.randint(0, 23), minutes=RNG.randint(0, 59))
            if when > now:
                when = now - timedelta(minutes=RNG.randint(1, 50))
            try:
                if RNG.random() < 0.22:  # bill / supplier payment
                    u = RNG.choice(people)
                    b = RNG.choice([b for b in billers if b.country.region == u.region] if RNG.random() < .7 else billers)
                    usd = Decimal(RNG.randint(15, 180 if b.category not in ("SUPPLIER", "SHOP") else 1500))
                    w = u.primary_wallet
                    amt = w.currency.quantize(usd * w.currency.usd_rate)
                    txn = services.pay_bill(u, b, amt, w, str(RNG.randint(10**7, 10**9)), note=f"[demo] {b.name}")
                else:
                    a, bregion, _, size = RNG.choices(CORRIDORS, weights)[0]
                    s_, r_ = RNG.choice(by_region[a]), RNG.choice(by_region[bregion])
                    if s_ == r_:
                        continue
                    usd = Decimal(max(10, int(RNG.lognormvariate(0, .6) * size)))
                    w = s_.primary_wallet
                    txn = services.transfer(s_, r_, w.currency.quantize(usd * w.currency.usd_rate), w,
                                            note=f"[demo] {RNG.choice(notes)}")
                _backdate(txn, when)
                n += 1
            except services.PaymentError:
                continue

    # A few pending requests, a frozen account, a rejected KYC
    for _ in range(4):
        a, b = RNG.sample(people, 2)
        r = services.create_request(a, b, a.primary_wallet.currency.quantize(Decimal(RNG.randint(20, 200)) * a.primary_wallet.currency.usd_rate), "[demo] Invoice")
        PaymentRequest.objects.filter(pk=r.pk).update(created_at=now - timedelta(hours=RNG.randint(1, 60)))
    frozen = people[13]
    frozen.is_frozen, frozen.frozen_reason = True, "Unusual login pattern; awaiting customer call-back"
    frozen.save(update_fields=["is_frozen", "frozen_reason"])
    AdminAction.objects.create(staff=compliance, action="freeze", target=frozen.username, detail=frozen.frozen_reason)

    # KYC queue: applicants waiting for review, with ID and selfie images
    palette = [((233, 238, 247), (22, 64, 143)), ((240, 246, 236), (31, 158, 53)), ((250, 243, 230), (183, 121, 31))]
    for i, (iso, first, last, id_type) in enumerate(PENDING):
        u, _ = _make_user(iso, first, last, f"{first}.{last}".lower())
        u.date_joined = now - timedelta(hours=6 + i * 7)
        u.save(update_fields=["date_joined"])
        p, _ = KYCProfile.objects.get_or_create(user=u)
        bg, fg = palette[i % 3]
        p.legal_name, p.nationality, p.id_type = f"{first} {last}", u.country, id_type
        p.date_of_birth = (now - timedelta(days=365 * RNG.randint(22, 55))).date()
        p.address_line, p.city = f"{RNG.randint(2, 180)} Market Street", {"NG": "Lagos", "KE": "Nairobi", "IN": "Pune",
                                                                            "GH": "Accra", "US": "Atlanta"}[iso]
        p.occupation = RNG.choice(["Trader", "Nurse", "Engineer", "Shop owner", "Teacher"])
        p.source_of_funds = RNG.choice(["Business income", "Salary / employment", "Savings"])
        p.id_number = f"{iso}{RNG.randint(10**6, 10**7 - 1)}"
        p.id_expiry = (now + timedelta(days=RNG.randint(300, 2500))).date()
        p.id_front.save("front.png", ContentFile(_png(240, 150, bg, fg)), save=False)
        if id_type != "PASSPORT":
            p.id_back.save("back.png", ContentFile(_png(240, 150, bg, (120, 130, 150), 6)), save=False)
        p.selfie.save("selfie.png", ContentFile(_png(150, 180, (226, 232, 240), fg, 0)), save=False)
        p.status, p.submitted_at = "PENDING", now - timedelta(hours=5 + i * 7)
        if i == len(PENDING) - 1:
            p.status, p.reviewed_at, p.reviewed_by = "REJECTED", now - timedelta(hours=2), compliance
            p.rejection_reason = "The selfie was too dark to match your licence photo. Please retake it in good light."
            AdminAction.objects.create(staff=compliance, action="kyc_reject", target=u.username, detail=p.rejection_reason)
        p.save()

    # 7 days of hourly rate history ending at today's rates (for sparklines and 24h change)
    for c in Currency.objects.exclude(code="USD"):
        v = float(c.usd_rate)
        pts = [RateHistory(currency=c, usd_rate=c.usd_rate, at=now)]
        for h in range(1, 7 * 24 + 1):  # walk backwards from today's rate
            v *= 1 + RNG.uniform(-0.0012, 0.0012)
            pts.append(RateHistory(currency=c, usd_rate=Decimal(str(round(v, 8))), at=now - timedelta(hours=h)))
        RateHistory.objects.bulk_create(pts)

    AdminAction.objects.create(staff=staff, action="fx_settings", target="FXConfig", detail="refresh_seconds=60, quote_lock_seconds=30")
    return n
