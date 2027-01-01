from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import services
from .forms import BillPayForm, ConvertForm, DepositForm, OpenWalletForm, RequestForm, SendForm, WithdrawForm
from .models import Biller, Country, Currency, PaymentRequest, Region, Transaction, Wallet
from .services import PaymentError


CALC_FLAGS = {"USD": "US", "CAD": "CA", "MXN": "MX", "BRL": "BR", "CNY": "CN", "INR": "IN", "JPY": "JP",
              "SGD": "SG", "AED": "AE", "KES": "KE", "NGN": "NG", "GHS": "GH", "ZAR": "ZA", "XOF": "SN",
              "UGX": "UG", "TZS": "TZ", "RWF": "RW", "EGP": "EG", "MAD": "MA", "ETB": "ET", "GBP": "GB",
              "EUR": "EU", "XAF": "CM", "PHP": "PH", "PKR": "PK"}


def _flag(code):
    cc = CALC_FLAGS.get(code)
    return "".join(chr(127397 + ord(ch)) for ch in cc) if cc else ""


def home(request):
    from django.conf import settings
    from . import fx
    try:
        fx.ensure_fresh()
    except Exception:  # the calculator still works from the last saved rates
        pass
    rules = settings.RDGCASH
    currencies = [{"code": c.code, "name": c.name, "decimals": c.decimals, "rate": str(c.usd_rate), "flag": _flag(c.code)}
                  for c in Currency.objects.order_by("code")]
    codes = [c["code"] for c in currencies]
    return render(request, "wallet/home.html", {
        "calc": {
            "currencies": currencies,
            "src": "USD" if "USD" in codes else (codes[0] if codes else ""),
            "dst": next((c for c in ("NGN", "KES", "GHS") if c in codes), codes[-1] if codes else ""),
            "xb_fee": str(rules["CROSS_BORDER_FEE_PERCENT"]),
            "dom_fee": str(rules["DOMESTIC_FEE_PERCENT"]),
            "limit_usd": str(rules.get("MAX_TRANSACTION_USD", rules.get("TRANSACTION_LIMIT_USD", "10000"))),
        },
    })


def _user_transactions(user):
    return (
        Transaction.objects.filter(Q(sender_wallet__user=user) | Q(receiver_wallet__user=user))
        .select_related("sender_wallet__user", "receiver_wallet__user", "currency_sent", "currency_received", "biller")
        .distinct()
    )


def _annotate(txns, user):
    """Attach direction/counterparty/signed amount for display."""
    out = []
    for t in txns:
        outgoing = t.sender_wallet and t.sender_wallet.user_id == user.id
        incoming = t.receiver_wallet and t.receiver_wallet.user_id == user.id
        if outgoing and incoming:  # own-wallet conversion
            t.direction, t.counterparty = "convert", f"{t.currency_sent_id} → {t.currency_received_id}"
            t.display_amount, t.display_currency = -t.total_debited, t.currency_sent_id
        elif outgoing:
            t.direction = "out"
            t.counterparty = t.biller.name if t.biller else (
                t.receiver_wallet.user.display_name if t.receiver_wallet else f"Withdrawal to {t.channel}")
            t.display_amount, t.display_currency = -t.total_debited, t.currency_sent_id
        else:
            t.direction = "in"
            t.counterparty = t.sender_wallet.user.display_name if t.sender_wallet else f"Added via {t.channel}"
            t.display_amount, t.display_currency = t.amount_received, t.currency_received_id
        out.append(t)
    return out



@login_required
def dashboard(request):
    user = request.user
    wallets = list(user.wallets.select_related("currency"))
    primary = user.primary_wallet
    total = Decimal("0")
    if primary:
        for w in wallets:
            total += w.balance * services.fx_rate(w.currency, primary.currency)
        total = primary.currency.quantize(total)
    return render(request, "wallet/dashboard.html", {
        "wallets": wallets,
        "primary": primary,
        "total": total,
        "recent": _annotate(_user_transactions(user)[:6], user),
        "incoming_requests": user.requests_received.filter(status="PENDING").select_related("requester", "currency")[:3],
        "ticker": Currency.objects.filter(code__in=["USD", "CNY", "KES", "NGN", "INR", "GHS", "ZAR", "MXN", "AED"])
                          .exclude(code=primary.currency_id if primary else "")[:8],
    })


# ----------------------------------------------------------------------- Send


@login_required
def send(request):
    user = request.user
    form = SendForm(request.POST or None, user=user, initial={"recipient": request.GET.get("to", "")})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        recipient = services.find_user(d["recipient"])
        if recipient is None:
            form.add_error("recipient", "No RDGCASH user found with that phone, email or username.")
        elif recipient == user:
            form.add_error("recipient", "You cannot send money to yourself.")
        else:
            try:
                if request.POST.get("step") == "confirm":
                    txn = services.transfer(user, recipient, d["amount"], d["wallet"], note=d["note"],
                                            lock_token=request.POST.get("lock_token", ""))
                    messages.success(request, f"Sent! {recipient.display_name} received "
                                              f"{txn.currency_received.symbol}{txn.amount_received:,} {txn.currency_received_id}.")
                    return redirect("transaction_detail", reference=txn.reference)
                dest = services.receiving_wallet(recipient)
                quote = services.get_quote(d["amount"], d["wallet"].currency, dest.currency,
                                           cross_border=user.region != recipient.region)
                return render(request, "wallet/confirm.html", {
                    "form": form, "quote": quote, "recipient": recipient, "title": "Review transfer",
                    "action": "Send money",
                })
            except services.QuoteExpired as e:
                messages.info(request, str(e))
                return render(request, "wallet/confirm.html", {
                    "form": form, "quote": e.quote, "recipient": recipient, "title": "Review transfer",
                    "action": "Send money"})
            except PaymentError as e:
                form.add_error(None, str(e))
    return render(request, "wallet/send.html", {"form": form})


# -------------------------------------------------------------------- Receive


@login_required
def receive(request):
    user = request.user
    req_form = RequestForm(prefix="req")
    dep_form = DepositForm(user=user, prefix="dep")
    if request.method == "POST":
        try:
            if "req-payer" in request.POST:
                req_form = RequestForm(request.POST, prefix="req")
                if req_form.is_valid():
                    d = req_form.cleaned_data
                    r = services.create_request(user, services.find_user(d["payer"]), d["amount"], d["note"])
                    messages.success(request, f"Request for {r.currency.symbol}{r.amount:,} sent to {r.payer.display_name}.")
                    return redirect("receive")
            else:
                dep_form = DepositForm(request.POST, user=user, prefix="dep")
                if dep_form.is_valid():
                    d = dep_form.cleaned_data
                    txn = services.deposit(user, d["wallet"], d["amount"], d["channel"])
                    messages.success(request, f"{txn.currency_received.symbol}{txn.amount_received:,} added to your wallet.")
                    return redirect("dashboard")
        except PaymentError as e:
            messages.error(request, str(e))
    return render(request, "wallet/receive.html", {
        "req_form": req_form, "dep_form": dep_form,
        "receive_wallet": services.receiving_wallet(user),
        "outgoing": user.requests_made.select_related("payer", "currency")[:10],
    })


# ------------------------------------------------------------------------ Pay


@login_required
def pay(request):
    billers = Biller.objects.filter(is_active=True).select_related("country__currency")
    region = request.GET.get("region") or request.user.region
    category = request.GET.get("category", "")
    country = request.GET.get("country", "")
    if region in Region.values:
        billers = billers.filter(country__region=region)
    if category:
        billers = billers.filter(category=category)
    if country:
        billers = billers.filter(country_id=country)
    return render(request, "wallet/pay.html", {
        "billers": billers, "region": region, "category": category, "country": country,
        "regions": Region.choices, "categories": Biller.Category.choices,
        "countries": Country.objects.filter(region=region) if region in Region.values else Country.objects.all(),
    })


@login_required
def pay_biller(request, pk):
    user = request.user
    biller = get_object_or_404(Biller.objects.select_related("country__currency", "owner"), pk=pk, is_active=True)
    form = BillPayForm(request.POST or None, user=user, biller=biller)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        biller_cur = services.receiving_wallet(biller.owner).currency
        try:
            token = request.POST.get("lock_token", "") if request.POST.get("step") == "confirm" else None
            locked = services.fx.read_lock(token, d["wallet"].currency_id, biller_cur.code, request.POST.get("send_amount") or 0) if token else None
            send_amount = (services.amount_to_send(d["amount"], d["wallet"].currency, biller_cur, rate=locked)
                           if locked else None)
            if send_amount is None:
                services._fresh(d["wallet"].currency, biller_cur)
                send_amount = services.amount_to_send(d["amount"], d["wallet"].currency, biller_cur)
            if request.POST.get("step") == "confirm":
                txn = services.pay_bill(user, biller, send_amount, d["wallet"], d["account"], lock_token=token)
                messages.success(request, f"Paid {biller.name}. Reference {txn.reference}.")
                return redirect("transaction_detail", reference=txn.reference)
            quote = services.get_quote(send_amount, d["wallet"].currency, biller_cur,
                                       cross_border=user.region != biller.owner.region)
            return render(request, "wallet/confirm.html", {
                "form": form, "quote": quote, "biller": biller, "title": f"Pay {biller.name}", "action": "Pay now",
            })
        except services.QuoteExpired as e:
            messages.info(request, str(e))
            return render(request, "wallet/confirm.html", {
                "form": form, "quote": e.quote, "biller": biller, "title": f"Pay {biller.name}", "action": "Pay now"})
        except PaymentError as e:
            form.add_error(None, str(e))
    return render(request, "wallet/pay_biller.html", {"form": form, "biller": biller})


# ------------------------------------------------------------------- Requests


@login_required
def requests_view(request):
    user = request.user
    incoming = user.requests_received.select_related("requester__country", "currency")
    return render(request, "wallet/requests.html", {
        "incoming": incoming,
        "outgoing": user.requests_made.select_related("payer", "currency"),
        "wallets": user.wallets.select_related("currency"),
    })


@login_required
@require_POST
def request_action(request, pk, action):
    if action not in ("pay", "decline", "cancel"):
        raise Http404
    req = get_object_or_404(PaymentRequest, Q(payer=request.user) | Q(requester=request.user), pk=pk)
    try:
        if action == "pay":
            wallet = get_object_or_404(Wallet, pk=request.POST.get("wallet"), user=request.user)
            txn = services.pay_request(request.user, req, wallet)
            messages.success(request, f"Paid {req.requester.display_name}. Reference {txn.reference}.")
        else:
            services.close_request(request.user, req)
            messages.info(request, f"Request {req.get_status_display().lower()}.")
    except PaymentError as e:
        messages.error(request, str(e))
    return redirect("requests")


# ------------------------------------------------------- Wallets & history


@login_required
def wallets(request):
    user = request.user
    open_form = OpenWalletForm(prefix="open")
    conv_form = ConvertForm(user=user, prefix="conv")
    wd_form = WithdrawForm(user=user, prefix="wd")
    if request.method == "POST":
        try:
            if "open-currency" in request.POST:
                open_form = OpenWalletForm(request.POST, prefix="open")
                if open_form.is_valid():
                    services.ensure_wallet(user, open_form.cleaned_data["currency"])
                    messages.success(request, f"{open_form.cleaned_data['currency'].code} wallet opened.")
                    return redirect("wallets")
            elif "conv-amount" in request.POST:
                conv_form = ConvertForm(request.POST, user=user, prefix="conv")
                if conv_form.is_valid():
                    d = conv_form.cleaned_data
                    txn = services.convert(user, d["wallet"], d["to_currency"], d["amount"])
                    messages.success(request, f"Converted to {txn.currency_received.symbol}{txn.amount_received:,} {txn.currency_received_id}.")
                    return redirect("wallets")
            else:
                wd_form = WithdrawForm(request.POST, user=user, prefix="wd")
                if wd_form.is_valid():
                    d = wd_form.cleaned_data
                    services.withdraw(user, d["wallet"], d["amount"], d["channel"])
                    messages.success(request, "Withdrawal submitted.")
                    return redirect("wallets")
        except PaymentError as e:
            messages.error(request, str(e))
    return render(request, "wallet/wallets.html", {
        "wallets": user.wallets.select_related("currency"),
        "open_form": open_form, "conv_form": conv_form, "wd_form": wd_form,
    })


@login_required
def transactions(request):
    qs = _user_transactions(request.user)
    kind = request.GET.get("kind", "")
    if kind:
        qs = qs.filter(kind=kind)
    page = Paginator(qs, 20).get_page(request.GET.get("page"))
    page.object_list = _annotate(page.object_list, request.user)
    return render(request, "wallet/transactions.html", {"page": page, "kind": kind, "kinds": Transaction.Kind.choices})


@login_required
def transaction_detail(request, reference):
    txn = get_object_or_404(_user_transactions(request.user), reference=reference)
    return render(request, "wallet/transaction_detail.html", {"t": _annotate([txn], request.user)[0]})
