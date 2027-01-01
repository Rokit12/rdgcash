"""RDGCASH staff dashboard (/staff/).

Every page requires a staff account. Actions additionally check Django
permissions, so you can give a compliance officer KYC rights without
access to FX settings, for example. Every action is written to the audit log.
"""
import csv
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import TruncDate
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import AdminAction, KYCProfile, User
from accounts.staff import ROLES as STAFF_ROLES
from wallet import fx
from wallet.models import Biller, Country, Currency, FXConfig, RateFetch, RateHistory, Region, Transaction, Wallet

ZERO = Decimal("0")

staff_member_required = user_passes_test(lambda u: u.is_active and u.is_staff, login_url="bo_login")


def _need(request, perm):
    if not request.user.has_perm(perm):
        raise PermissionDenied


def _log(request, action, target, detail=""):
    AdminAction.objects.create(staff=request.user, action=action, target=str(target)[:120], detail=detail[:300])


def _customers():
    return User.objects.filter(is_staff=False).exclude(billers__isnull=False).distinct()


# ------------------------------------------------------------------ overview


@staff_member_required
def overview(request):
    now = timezone.now()
    d30, d7, today = now - timedelta(days=30), now - timedelta(days=7), now.replace(hour=0, minute=0, second=0, microsecond=0)
    customers = _customers()
    n_customers = customers.count()
    verified = customers.filter(kyc__status="VERIFIED").count()
    tx = Transaction.objects.filter(status="COMPLETED")
    moves = tx.exclude(kind__in=["DEPOSIT", "WITHDRAWAL"])
    agg30 = moves.filter(created_at__gte=d30).aggregate(v=Sum("amount_usd"), f=Sum("fee_usd"), n=Count("id"))
    prev = moves.filter(created_at__gte=now - timedelta(days=60), created_at__lt=d30).aggregate(v=Sum("amount_usd"))
    vol30, prev30 = agg30["v"] or ZERO, prev["v"] or ZERO
    xb30 = moves.filter(created_at__gte=d30, cross_border=True).aggregate(v=Sum("amount_usd"))["v"] or ZERO

    # Daily volume, 30 days
    daily = {r["d"]: r for r in moves.filter(created_at__gte=d30).annotate(d=TruncDate("created_at"))
             .values("d").annotate(v=Sum("amount_usd"), f=Sum("fee_usd"), n=Count("id"))}
    days = [(today - timedelta(days=i)).date() for i in range(29, -1, -1)]
    chart_daily = {
        "labels": [d.strftime("%b %d") for d in days],
        "volume": [float(daily.get(d, {}).get("v") or 0) for d in days],
        "fees": [float(daily.get(d, {}).get("f") or 0) for d in days],
    }

    # Corridors (sender region → receiver region)
    corr = (moves.filter(created_at__gte=d30, sender_wallet__isnull=False, receiver_wallet__isnull=False)
            .values(a=F("sender_wallet__user__country__region"), b=F("receiver_wallet__user__country__region"))
            .annotate(v=Sum("amount_usd"), n=Count("id")).order_by("-v"))
    names = dict(Region.choices)
    corridors = [{"label": f"{names.get(c['a'], c['a'])} → {names.get(c['b'], c['b'])}", "v": c["v"] or ZERO,
                  "n": c["n"], "xb": c["a"] != c["b"]} for c in corr]
    top = corridors[0]["v"] if corridors else 1
    for c in corridors:
        c["pct"] = float(c["v"] / top * 100) if top else 0

    kinds = list(moves.filter(created_at__gte=d30).values("kind").annotate(v=Sum("amount_usd"), n=Count("id")).order_by("-v"))
    kind_names = dict(Transaction.Kind.choices)
    chart_kinds = {"labels": [kind_names[k["kind"]] for k in kinds], "values": [float(k["v"] or 0) for k in kinds]}

    signups = customers.filter(date_joined__gte=d7).count()
    return render(request, "backoffice/overview.html", {
        "kpi": {
            "customers": n_customers, "signups7": signups,
            "verified_pct": round(verified / n_customers * 100) if n_customers else 0,
            "pending_kyc": KYCProfile.objects.filter(status="PENDING").count(),
            "frozen": customers.filter(is_frozen=True).count(),
            "vol30": vol30, "vol_change": round(float((vol30 - prev30) / prev30 * 100), 1) if prev30 > vol30 * Decimal("0.1") else None,
            "fees30": agg30["f"] or ZERO, "tx30": agg30["n"] or 0,
            "vol_today": moves.filter(created_at__gte=today).aggregate(v=Sum("amount_usd"))["v"] or ZERO,
            "xb_share": round(float(xb30 / vol30 * 100)) if vol30 else 0,
            "float_usd": sum((w.balance / w.currency.usd_rate for w in Wallet.objects.select_related("currency")), ZERO),
        },
        "chart_daily": chart_daily, "chart_kinds": chart_kinds, "corridors": corridors[:6],
        "recent": tx.select_related("sender_wallet__user", "receiver_wallet__user", "biller")[:8],
        "recent_signups": customers.select_related("country", "kyc").order_by("-date_joined")[:8],
        "recent_kyc": KYCProfile.objects.exclude(submitted_at=None).select_related("user__country", "reviewed_by")
                                        .order_by("-submitted_at")[:8],
        "signups_today": customers.filter(date_joined__gte=today).count(),
        "fx": fx.status(),
    })


# ----------------------------------------------------------------------- KYC


@staff_member_required
def kyc_queue(request):
    status = request.GET.get("status", "PENDING")
    qs = KYCProfile.objects.select_related("user__country", "nationality", "reviewed_by")
    if status:
        qs = qs.filter(status=status)
    # The pending queue is worked oldest first; every other view shows the newest first.
    qs = qs.order_by("submitted_at") if status == "PENDING" else qs.order_by(F("submitted_at").desc(nulls_last=True), "-user__date_joined")
    counts = dict(KYCProfile.objects.values_list("status").annotate(n=Count("id")))
    return render(request, "backoffice/kyc_queue.html", {
        "page": Paginator(qs, 25).get_page(request.GET.get("page")), "status": status,
        "statuses": KYCProfile.Status.choices, "counts": counts})


@staff_member_required
def kyc_detail(request, pk):
    p = get_object_or_404(KYCProfile.objects.select_related("user__country", "nationality", "reviewed_by"), pk=pk)
    if request.method == "POST":
        _need(request, "accounts.change_kycprofile")
        action = request.POST.get("action")
        if action == "approve":
            p.status, p.rejection_reason = KYCProfile.Status.VERIFIED, ""
        elif action == "reject":
            reason = request.POST.get("reason", "").strip()
            if not reason:
                messages.error(request, "Give the customer a reason so they know what to fix.")
                return redirect("bo_kyc_detail", pk=pk)
            p.status, p.rejection_reason = KYCProfile.Status.REJECTED, reason[:200]
        else:
            return redirect("bo_kyc_detail", pk=pk)
        p.reviewed_at, p.reviewed_by = timezone.now(), request.user
        p.save()
        if action == "approve":
            from wallet.services import grant_demo_credit
            p.user.refresh_from_db()
            if grant_demo_credit(p.user):
                messages.info(request, f"Demo credit added to {p.user.display_name}'s wallet.")
        _log(request, f"kyc_{action}", p.user.username, p.rejection_reason)
        messages.success(request, f"{p.user.display_name} {'verified' if action == 'approve' else 'sent back for resubmission'}.")
        nxt = KYCProfile.objects.filter(status="PENDING").order_by("submitted_at").first()
        return redirect("bo_kyc_detail", pk=nxt.pk) if nxt else redirect("bo_kyc")
    docs = [(f, label, getattr(p, f)) for f, label in (("id_front", "ID front"), ("id_back", "ID back"),
                                                         ("selfie", "Selfie"), ("business_document", "Business document"))
            if getattr(p, f)]
    age = None
    if p.date_of_birth:
        t = timezone.now().date()
        age = t.year - p.date_of_birth.year - ((t.month, t.day) < (p.date_of_birth.month, p.date_of_birth.day))
    return render(request, "backoffice/kyc_detail.html", {"p": p, "docs": docs, "age": age})


# --------------------------------------------------------------------- Users


@staff_member_required
def users(request):
    qs = _customers().select_related("country", "kyc").annotate(n_tx=Count("wallets__outgoing", distinct=True))
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q) |
                       Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(business_name__icontains=q))
    f = request.GET.get("filter", "")
    if f == "verified":
        qs = qs.filter(kyc__status="VERIFIED")
    elif f == "unverified":
        qs = qs.exclude(kyc__status="VERIFIED")
    elif f == "frozen":
        qs = qs.filter(is_frozen=True)
    elif f == "merchant":
        qs = qs.filter(is_merchant=True)
    region = request.GET.get("region", "")
    if region:
        qs = qs.filter(country__region=region)
    joined = request.GET.get("joined", "")
    if joined in ("1", "7", "30"):
        qs = qs.filter(date_joined__gte=timezone.now() - timedelta(days=int(joined)))
    return render(request, "backoffice/users.html", {"joined": joined,
        "page": Paginator(qs.order_by("-date_joined"), 25).get_page(request.GET.get("page")),
        "q": q, "filter": f, "region": region, "regions": Region.choices})


@staff_member_required
def user_detail(request, pk):
    u = get_object_or_404(User.objects.select_related("country", "kyc"), pk=pk)
    if request.method == "POST":
        _need(request, "accounts.change_user")
        if request.POST.get("action") == "freeze":
            reason = request.POST.get("reason", "").strip() or "Under review"
            u.is_frozen, u.frozen_reason = True, reason[:200]
            _log(request, "freeze", u.username, reason)
            messages.warning(request, f"{u.display_name}'s account is frozen.")
        elif request.POST.get("action") == "unfreeze":
            u.is_frozen, u.frozen_reason = False, ""
            _log(request, "unfreeze", u.username)
            messages.success(request, f"{u.display_name}'s account is active again.")
        u.save(update_fields=["is_frozen", "frozen_reason"])
        return redirect("bo_user", pk=pk)
    wallets = list(u.wallets.select_related("currency"))
    txns = (Transaction.objects.filter(Q(sender_wallet__user=u) | Q(receiver_wallet__user=u))
            .select_related("sender_wallet__user", "receiver_wallet__user", "biller").distinct()[:20])
    stats = Transaction.objects.filter(sender_wallet__user=u).exclude(kind="WITHDRAWAL").aggregate(v=Sum("amount_usd"), n=Count("id"))
    return render(request, "backoffice/user_detail.html", {
        "u": u, "wallets": wallets, "txns": txns, "stats": stats,
        "balance_usd": sum((w.balance / w.currency.usd_rate for w in wallets), ZERO),
        "log": AdminAction.objects.filter(target=u.username)[:10]})


# -------------------------------------------------------------- Transactions


def _tx_filtered(request):
    qs = (Transaction.objects.select_related("sender_wallet__user__country", "receiver_wallet__user__country", "biller")
          .order_by("-created_at"))
    g = request.GET
    if g.get("kind"):
        qs = qs.filter(kind=g["kind"])
    if g.get("xb") == "1":
        qs = qs.filter(cross_border=True)
    if g.get("min"):
        try:
            qs = qs.filter(amount_usd__gte=Decimal(g["min"]))
        except Exception:
            pass
    if g.get("days"):
        qs = qs.filter(created_at__gte=timezone.now() - timedelta(days=int(g["days"])))
    if g.get("q"):
        q = g["q"].strip()
        qs = qs.filter(Q(reference__icontains=q) | Q(sender_wallet__user__username__icontains=q) |
                       Q(receiver_wallet__user__username__icontains=q) | Q(biller__name__icontains=q))
    return qs


@staff_member_required
def transactions(request):
    qs = _tx_filtered(request)
    if request.GET.get("export") == "csv":
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="rdgcash-transactions.csv"'
        w = csv.writer(resp)
        w.writerow(["reference", "created_at", "kind", "status", "sender", "receiver", "amount_sent", "currency_sent",
                    "fee", "amount_received", "currency_received", "rate", "amount_usd", "fee_usd", "cross_border"])
        for t in qs[:50000]:
            w.writerow([t.reference, t.created_at.isoformat(), t.kind, t.status,
                        t.sender_wallet.user.username if t.sender_wallet else "",
                        t.receiver_wallet.user.username if t.receiver_wallet else "",
                        t.amount_sent, t.currency_sent_id, t.fee, t.amount_received, t.currency_received_id,
                        t.rate, t.amount_usd, t.fee_usd, t.cross_border])
        _log(request, "export_csv", "transactions", request.GET.urlencode())
        return resp
    totals = qs.aggregate(v=Sum("amount_usd"), f=Sum("fee_usd"), n=Count("id"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "backoffice/transactions.html", {
        "page": Paginator(qs, 30).get_page(request.GET.get("page")), "totals": totals, "g": request.GET,
        "kinds": Transaction.Kind.choices, "qs": params.urlencode()})


# ------------------------------------------------------------------------ FX


class FXConfigForm(forms.ModelForm):
    class Meta:
        model = FXConfig
        fields = ["provider", "refresh_seconds", "quote_lock_seconds", "markup_percent", "max_stale_minutes", "paused"]

    def clean_refresh_seconds(self):
        v = self.cleaned_data["refresh_seconds"]
        if v < 5:
            raise forms.ValidationError("Use at least 5 seconds.")
        return v


@staff_member_required
def fx_view(request):
    cfg = FXConfig.get()
    form = FXConfigForm(instance=cfg)
    if request.method == "POST":
        _need(request, "wallet.change_fxconfig")
        if request.POST.get("action") == "refresh":
            f = fx.refresh_rates(force=True)
            _log(request, "fx_refresh", cfg.provider, "ok" if f and f.ok else (f.error if f else ""))
            if f and f.ok:
                messages.success(request, f"Rates refreshed from {cfg.get_provider_display()}: {f.currencies_updated} changed.")
            else:
                messages.error(request, f"Refresh failed: {f.error if f else 'paused'}. The last good rates are still in use.")
            return redirect("bo_fx")
        form = FXConfigForm(request.POST, instance=cfg)
        if form.is_valid():
            changed = ", ".join(f"{k}={form.cleaned_data[k]}" for k in form.changed_data)
            form.save()
            _log(request, "fx_settings", "FXConfig", changed)
            messages.success(request, "FX settings saved.")
            return redirect("bo_fx")
    since = timezone.now() - timedelta(days=7)
    hist = {}
    for h in RateHistory.objects.filter(at__gte=since).order_by("at").values("currency_id", "usd_rate", "at"):
        hist.setdefault(h["currency_id"], []).append(float(h["usd_rate"]))
    rows = []
    for c in Currency.objects.exclude(code="USD"):
        ch = fx.change_24h(c)
        rows.append({"c": c, "change": ch, "spark": hist.get(c.code, [])[-60:],
                     "customer": c.usd_rate * (1 - cfg.markup_percent / 100)})
    return render(request, "backoffice/fx.html", {
        "form": form, "st": fx.status(), "rows": rows, "fetches": RateFetch.objects.all()[:15]})


# -------------------------------------------------------------------- Billers


class BillerForm(forms.ModelForm):
    class Meta:
        model = Biller
        fields = ["name", "category", "country", "account_label"]


@staff_member_required
def billers(request):
    form = BillerForm()
    if request.method == "POST":
        _need(request, "wallet.change_biller")
        if "toggle" in request.POST:
            b = get_object_or_404(Biller, pk=request.POST["toggle"])
            b.is_active = not b.is_active
            b.save(update_fields=["is_active"])
            _log(request, "biller_" + ("enable" if b.is_active else "disable"), b.name)
            return redirect(request.get_full_path())
        form = BillerForm(request.POST)
        if form.is_valid():
            from wallet.services import ensure_wallet
            b = form.save(commit=False)
            n = Biller.objects.count() + 1
            owner = User.objects.create(username=f"biller{n:03d}x{timezone.now():%H%M%S}", email=f"biller{n}-{timezone.now().timestamp():.0f}@billers.rdgcash.local",
                                        phone=f"+998{int(timezone.now().timestamp()) % 10**9:09d}", country=b.country,
                                        is_merchant=True, business_name=b.name)
            owner.set_unusable_password()
            owner.save()
            KYCProfile.objects.create(user=owner, status="VERIFIED", legal_name=b.name, nationality=b.country,
                                      reviewed_at=timezone.now(), reviewed_by=request.user)
            ensure_wallet(owner, b.country.currency)
            b.owner = owner
            b.save()
            _log(request, "biller_add", b.name, b.country_id)
            messages.success(request, f"{b.name} added.")
            return redirect("bo_billers")
    qs = Biller.objects.select_related("country").annotate(
        n=Count("transaction"), v=Sum("transaction__amount_usd")).order_by("country__region", "country__name", "name")
    region = request.GET.get("region", "")
    if region:
        qs = qs.filter(country__region=region)
    return render(request, "backoffice/billers.html", {"billers": qs, "form": form, "region": region,
                                                       "regions": Region.choices})


@staff_member_required
def audit(request):
    return render(request, "backoffice/audit.html", {
        "page": Paginator(AdminAction.objects.select_related("staff"), 40).get_page(request.GET.get("page"))})


# ---------------------------------------------------------------- Staff logins


class StaffForm(forms.Form):
    username = forms.RegexField(regex=r"^[\w.@+-]{3,30}$", max_length=30,
                                error_messages={"invalid": "Use 3–30 letters, numbers or . @ + - _"})
    first_name = forms.CharField(max_length=60)
    last_name = forms.CharField(max_length=60, required=False)
    email = forms.EmailField()
    role = forms.ChoiceField(choices=list(STAFF_ROLES.items()))
    password = forms.CharField(required=False, widget=forms.PasswordInput(render_value=False),
                               help_text="Leave blank to generate a strong password (shown once).")

    def clean_username(self):
        u = self.cleaned_data["username"]
        if User.objects.filter(username__iexact=u).exists():
            raise forms.ValidationError("That username is taken.")
        return u

    def clean_email(self):
        e = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=e).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return e


def _superuser_only(request):
    if not request.user.is_superuser:
        raise PermissionDenied


@staff_member_required
def staff_logins(request):
    from django.core.exceptions import ValidationError
    from accounts import staff as st

    _superuser_only(request)
    form = StaffForm()
    if request.method == "POST":
        action = request.POST.get("action", "create")
        if action == "create":
            form = StaffForm(request.POST)
            if form.is_valid():
                d = form.cleaned_data
                pw = d["password"] or st.generate_password()
                try:
                    u, _ = st.create_staff(d["username"], d["email"], pw, d["role"], d["first_name"], d["last_name"])
                except ValidationError as e:
                    form.add_error("password", e)
                else:
                    _log(request, "staff_create", u.username, d["role"])
                    msg = f"Login created for {u.username} ({st.ROLES[d['role']].split(':')[0]})."
                    if not d["password"]:
                        msg += f" Password (copy it now, it won't be shown again): {pw}"
                    messages.success(request, msg)
                    return redirect("bo_staff")
        else:
            u = get_object_or_404(User, pk=request.POST.get("user"), is_staff=True)
            if action == "reset":
                pw = st.generate_password()
                u.set_password(pw)
                u.save(update_fields=["password"])
                _log(request, "staff_reset_password", u.username)
                messages.success(request, f"New password for {u.username} (copy it now, it won't be shown again): {pw}")
            elif action == "role" and request.POST.get("role") in st.ROLES:
                if u == request.user and request.POST["role"] != "ADMIN":
                    messages.error(request, "You can't remove your own administrator access.")
                else:
                    st.set_role(u, request.POST["role"])
                    _log(request, "staff_role", u.username, request.POST["role"])
                    messages.success(request, f"{u.username} is now {st.ROLES[request.POST['role']].split(':')[0]}.")
            elif action in ("deactivate", "activate"):
                if u == request.user:
                    messages.error(request, "You can't deactivate your own login.")
                else:
                    u.is_active = action == "activate"
                    u.save(update_fields=["is_active"])
                    _log(request, "staff_" + action, u.username)
                    messages.success(request, f"{u.username} {'can sign in again' if u.is_active else 'can no longer sign in'}.")
            return redirect("bo_staff")
    people = User.objects.filter(is_staff=True).prefetch_related("groups").order_by("-is_active", "username")
    rows = [{"u": u, "role": st.role_of(u)} for u in people]
    return render(request, "backoffice/staff.html", {"form": form, "rows": rows,
                                                     "roles": {k: v.split(":")[0] for k, v in st.ROLES.items()}})
