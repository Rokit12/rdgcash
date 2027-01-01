"""Money-movement logic. All balance changes go through this module.

Every operation runs inside one database transaction, locks the wallets it
touches (in a fixed order, to avoid deadlocks), and writes ledger entries.
"""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction as db_transaction
from django.db.models import Q

from . import fx
from .models import Biller, Currency, FXConfig, LedgerEntry, PaymentRequest, Transaction, Wallet

RULES = settings.RDGCASH
User = get_user_model()


class PaymentError(Exception):
    """Raised for any business-rule failure; message is safe to show users."""


class QuoteExpired(PaymentError):
    """The locked rate on the review screen expired; carries a fresh quote."""

    def __init__(self, quote):
        super().__init__("The exchange rate changed while you were reviewing. Here is the updated quote.")
        self.quote = quote


# --------------------------------------------------------------------------- FX


def fx_rate(src: Currency, dst: Currency) -> Decimal:
    """Units of `dst` per 1 unit of `src`, via USD."""
    if src.code == dst.code:
        return Decimal("1")
    return (dst.usd_rate / src.usd_rate).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)


def customer_rate(src: Currency, dst: Currency) -> Decimal:
    """Live mid-market rate minus the configured FX margin."""
    mid = fx_rate(src, dst)
    if src.code == dst.code:
        return mid
    markup = FXConfig.get().markup_percent
    return (mid * (1 - markup / 100)).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)


def _fresh(*currencies):
    """Make sure rates are current, then reload the given Currency objects."""
    fx.ensure_fresh()
    for c in currencies:
        c.refresh_from_db(fields=["usd_rate", "rate_updated_at"])


def amount_to_send(target: Decimal, src: Currency, dst: Currency, rate: Decimal | None = None) -> Decimal:
    """How much `src` to send so the recipient gets at least `target` in `dst`."""
    target = dst.quantize(Decimal(target))
    rate = rate or customer_rate(src, dst)
    if rate == 1:
        return src.quantize(target)
    step = Decimal(1).scaleb(-src.decimals)
    send = src.quantize(target / rate)
    while dst.quantize(send * rate) < target:
        send += step
    return send


def to_usd(amount: Decimal, currency: Currency) -> Decimal:
    return (Decimal(amount) / currency.usd_rate).quantize(Decimal("0.01"))


@dataclass
class Quote:
    amount: Decimal
    currency: Currency
    fee: Decimal
    fee_percent: Decimal
    total_debit: Decimal
    rate: Decimal
    amount_received: Decimal
    currency_received: Currency
    cross_border: bool
    lock_token: str = ""
    lock_seconds: int = 0
    mid_rate: Decimal = Decimal("1")

    def as_dict(self):
        return {
            "lock_token": self.lock_token,
            "lock_seconds": self.lock_seconds,
            "mid_rate": str(self.mid_rate),
            "amount": str(self.amount),
            "currency": self.currency.code,
            "fee": str(self.fee),
            "fee_percent": str(self.fee_percent),
            "total_debit": str(self.total_debit),
            "rate": str(self.rate),
            "amount_received": str(self.amount_received),
            "currency_received": self.currency_received.code,
            "cross_border": self.cross_border,
        }


def get_quote(amount, src: Currency, dst: Currency, cross_border: bool, rate: Decimal | None = None,
              refresh: bool = True) -> Quote:
    """Price a payment at the live rate (or at `rate` if one was locked)."""
    if refresh and src.code != dst.code:
        _fresh(src, dst)
    if src.code != dst.code and rate is None:
        try:
            fx.require_usable_rates()
        except fx.FXUnavailable as e:
            raise PaymentError(str(e))
    amount = src.quantize(Decimal(amount))
    if amount <= 0:
        raise PaymentError("Amount must be greater than zero.")
    if to_usd(amount, src) > RULES["MAX_TRANSACTION_USD"]:
        raise PaymentError(f"Amount exceeds the single-transaction limit of USD {RULES['MAX_TRANSACTION_USD']:,}.")

    if cross_border:
        pct = RULES["CROSS_BORDER_FEE_PERCENT"]
    elif src.code != dst.code:
        pct = RULES["FX_FEE_PERCENT"]
    else:
        pct = RULES["DOMESTIC_FEE_PERCENT"]

    fee = src.quantize(amount * pct / 100)
    rate = rate or customer_rate(src, dst)
    received = dst.quantize(amount * rate)
    lock_s = FXConfig.get().quote_lock_seconds if src.code != dst.code else 0
    token = fx.make_lock(src.code, dst.code, amount, rate, lock_s) if lock_s else ""
    return Quote(amount, src, fee, pct, amount + fee, rate, received, dst, cross_border,
                 token, lock_s, fx_rate(src, dst))


def require_verified(user):
    """Moving money out (or in from a card/bank) requires completed KYC and an unfrozen account."""
    if getattr(user, "is_frozen", False):
        raise PaymentError("Your account is on hold. Please contact support.")
    if not user.is_verified:
        raise PaymentError("Please verify your identity before sending, paying or adding money. "
                           "It takes about 3 minutes under Verify identity.")


# --------------------------------------------------------------------- Wallets


def ensure_wallet(user, currency: Currency) -> Wallet:
    wallet, created = Wallet.objects.get_or_create(user=user, currency=currency)
    if created and not user.wallets.filter(is_primary=True).exclude(pk=wallet.pk).exists():
        wallet.is_primary = True
        wallet.save(update_fields=["is_primary"])
    return wallet


def receiving_wallet(user) -> Wallet:
    """Where incoming money lands: the user's primary wallet (home currency)."""
    return user.primary_wallet or ensure_wallet(user, user.country.currency)


def find_user(identifier: str):
    """Look up a recipient by username, email or phone."""
    identifier = (identifier or "").strip()
    if not identifier:
        return None
    phone = identifier.replace(" ", "")
    return (
        User.objects.select_related("country__currency")
        .filter(Q(username__iexact=identifier) | Q(email__iexact=identifier) | Q(phone=phone), is_active=True)
        .first()
    )


def _lock(*wallet_ids):
    """Lock wallets in id order and return {id: wallet}."""
    ids = sorted({w for w in wallet_ids if w})
    return {w.id: w for w in Wallet.objects.select_for_update().filter(id__in=ids).select_related("currency")}


def _post(wallet: Wallet, txn: Transaction, amount: Decimal):
    wallet.balance = wallet.balance + amount
    if wallet.balance < 0:
        raise PaymentError("Insufficient balance.")
    wallet.save(update_fields=["balance"])
    LedgerEntry.objects.create(wallet=wallet, transaction=txn, amount=amount, balance_after=wallet.balance)


# ------------------------------------------------------------------ Transfers


def transfer(sender, recipient, amount, source_wallet: Wallet, kind=Transaction.Kind.TRANSFER, note="",
             biller: Biller | None = None, bill_account="", lock_token: str | None = None) -> Transaction:
    """Move money between users at the live rate.

    `lock_token` comes from the review screen. If it is still valid the
    customer gets exactly the rate they saw; if it has expired we raise
    QuoteExpired with a fresh quote instead of silently using a new rate.
    """
    _fresh(source_wallet.currency)
    locked_rate = None
    if lock_token is not None:
        dst = receiving_wallet(recipient).currency
        amt = source_wallet.currency.quantize(Decimal(amount))
        locked_rate = fx.read_lock(lock_token, source_wallet.currency_id, dst.code, amt)
        if locked_rate is None and source_wallet.currency_id != dst.code:
            raise QuoteExpired(get_quote(amt, source_wallet.currency, dst,
                                         cross_border=sender.region != recipient.region))
    return _transfer(sender, recipient, amount, source_wallet, kind, note, biller, bill_account, locked_rate)


@db_transaction.atomic
def _transfer(sender, recipient, amount, source_wallet, kind, note, biller, bill_account, locked_rate):
    require_verified(sender)
    if source_wallet.user_id != sender.id:
        raise PaymentError("You can only send from your own wallet.")
    if recipient.id == sender.id:
        raise PaymentError("You cannot send money to yourself. Use Convert to move between your wallets.")

    dest_wallet = receiving_wallet(recipient)
    wallets = _lock(source_wallet.id, dest_wallet.id)
    src, dst = wallets[source_wallet.id], wallets[dest_wallet.id]

    quote = get_quote(amount, src.currency, dst.currency, cross_border=sender.region != recipient.region,
                      rate=locked_rate, refresh=False)
    if src.balance < quote.total_debit:
        raise PaymentError(
            f"Insufficient balance. You need {quote.total_debit} {src.currency_id} "
            f"(including {quote.fee} fee) but have {src.balance}."
        )

    txn = Transaction.objects.create(
        kind=kind,
        sender_wallet=src,
        receiver_wallet=dst,
        amount_sent=quote.amount,
        currency_sent=src.currency,
        fee=quote.fee,
        amount_received=quote.amount_received,
        currency_received=dst.currency,
        rate=quote.rate,
        cross_border=quote.cross_border,
        amount_usd=to_usd(quote.amount, src.currency),
        fee_usd=to_usd(quote.fee, src.currency),
        biller=biller,
        bill_account=bill_account,
        note=note[:140],
    )
    _post(src, txn, -quote.total_debit)
    _post(dst, txn, quote.amount_received)
    return txn


def pay_bill(user, biller: Biller, amount, source_wallet: Wallet, account: str, note="",
             lock_token: str | None = None) -> Transaction:
    if not biller.is_active:
        raise PaymentError("This biller is not accepting payments right now.")
    if not account.strip():
        raise PaymentError(f"{biller.account_label} is required.")
    kind = (
        Transaction.Kind.MERCHANT_PAYMENT
        if biller.category in (Biller.Category.SUPPLIER, Biller.Category.SHOP)
        else Transaction.Kind.BILL_PAYMENT
    )
    return transfer(user, biller.owner, amount, source_wallet, kind=kind,
                    note=note or f"{biller.name} · {account}", biller=biller, bill_account=account.strip(),
                    lock_token=lock_token)


def convert(user, from_wallet: Wallet, to_currency: Currency, amount) -> Transaction:
    """Move money between two of the user's own wallets at the live rate (FX fee applies)."""
    _fresh(from_wallet.currency, to_currency)
    return _convert(user, from_wallet, to_currency, amount)


@db_transaction.atomic
def _convert(user, from_wallet: Wallet, to_currency: Currency, amount) -> Transaction:
    require_verified(user)
    if from_wallet.user_id != user.id:
        raise PaymentError("Invalid wallet.")
    if from_wallet.currency_id == to_currency.code:
        raise PaymentError("Choose a different currency to convert into.")
    to_wallet = ensure_wallet(user, to_currency)
    wallets = _lock(from_wallet.id, to_wallet.id)
    src, dst = wallets[from_wallet.id], wallets[to_wallet.id]
    quote = get_quote(amount, src.currency, dst.currency, cross_border=False, refresh=False)
    if src.balance < quote.total_debit:
        raise PaymentError("Insufficient balance.")
    txn = Transaction.objects.create(
        kind=Transaction.Kind.TRANSFER, sender_wallet=src, receiver_wallet=dst,
        amount_sent=quote.amount, currency_sent=src.currency, fee=quote.fee,
        amount_received=quote.amount_received, currency_received=dst.currency,
        rate=quote.rate, note="Currency conversion",
        amount_usd=to_usd(quote.amount, src.currency), fee_usd=to_usd(quote.fee, src.currency),
    )
    _post(src, txn, -quote.total_debit)
    _post(dst, txn, quote.amount_received)
    return txn


# ------------------------------------------------------------- Cash in / out


@db_transaction.atomic
def deposit(user, wallet: Wallet, amount, channel: str) -> Transaction:
    """Credit a wallet from an external channel.

    INTEGRATION POINT: in production this is called from the payment
    provider's webhook (Stripe, Flutterwave, M-Pesa Daraja, Alipay…) after
    the funds are confirmed — never directly from a user form.
    """
    require_verified(user)
    if wallet.user_id != user.id:
        raise PaymentError("Invalid wallet.")
    w = _lock(wallet.id)[wallet.id]
    amount = w.currency.quantize(Decimal(amount))
    if amount <= 0:
        raise PaymentError("Amount must be greater than zero.")
    if to_usd(amount, w.currency) > RULES["MAX_TRANSACTION_USD"]:
        raise PaymentError("Amount exceeds the single-transaction limit.")
    txn = Transaction.objects.create(
        kind=Transaction.Kind.DEPOSIT, receiver_wallet=w, amount_sent=amount, currency_sent=w.currency,
        amount_received=amount, currency_received=w.currency, channel=channel, amount_usd=to_usd(amount, w.currency),
    )
    _post(w, txn, amount)
    return txn


@db_transaction.atomic
def withdraw(user, wallet: Wallet, amount, channel: str) -> Transaction:
    """Debit a wallet to an external channel (bank / mobile money payout).

    INTEGRATION POINT: queue a payout with the provider here.
    """
    require_verified(user)
    if wallet.user_id != user.id:
        raise PaymentError("Invalid wallet.")
    w = _lock(wallet.id)[wallet.id]
    amount = w.currency.quantize(Decimal(amount))
    if amount <= 0:
        raise PaymentError("Amount must be greater than zero.")
    if w.balance < amount:
        raise PaymentError("Insufficient balance.")
    txn = Transaction.objects.create(
        kind=Transaction.Kind.WITHDRAWAL, sender_wallet=w, amount_sent=amount, currency_sent=w.currency,
        amount_received=amount, currency_received=w.currency, channel=channel, amount_usd=to_usd(amount, w.currency),
    )
    _post(w, txn, -amount)
    return txn


# ----------------------------------------------------------- Money requests


def create_request(requester, payer, amount, note="") -> PaymentRequest:
    """Request money. It is always requested in the currency the requester
    receives in (their primary wallet), so the payer is quoted exactly that."""
    if payer is None:
        raise PaymentError("No RDGCASH user found with that phone, email or username.")
    if payer.id == requester.id:
        raise PaymentError("You cannot request money from yourself.")
    currency = receiving_wallet(requester).currency
    amount = currency.quantize(Decimal(amount))
    if amount <= 0:
        raise PaymentError("Amount must be greater than zero.")
    return PaymentRequest.objects.create(requester=requester, payer=payer, amount=amount, currency=currency, note=note)


@db_transaction.atomic
def pay_request(payer, req: PaymentRequest, source_wallet: Wallet) -> Transaction:
    req = PaymentRequest.objects.select_for_update().get(pk=req.pk)
    if req.payer_id != payer.id:
        raise PaymentError("This request is not addressed to you.")
    if req.status != PaymentRequest.Status.PENDING:
        raise PaymentError(f"This request is already {req.get_status_display().lower()}.")
    send_amount = amount_to_send(req.amount, source_wallet.currency, req.currency)
    txn = transfer(payer, req.requester, send_amount, source_wallet,
                   kind=Transaction.Kind.REQUEST_PAYMENT, note=req.note or "Payment request")
    req.status = PaymentRequest.Status.PAID
    req.transaction = txn
    req.save(update_fields=["status", "transaction", "updated_at"])
    return txn


def close_request(user, req: PaymentRequest):
    if req.status != PaymentRequest.Status.PENDING:
        raise PaymentError("This request is no longer pending.")
    if req.payer_id == user.id:
        req.status = PaymentRequest.Status.DECLINED
    elif req.requester_id == user.id:
        req.status = PaymentRequest.Status.CANCELLED
    else:
        raise PaymentError("Not allowed.")
    req.save(update_fields=["status", "updated_at"])
    return req


def grant_demo_credit(user):
    """Credit the demo amount once (see RDGCASH['SIGNUP_DEMO_CREDIT_USD']). Returns the transaction or None."""
    usd = RULES.get("SIGNUP_DEMO_CREDIT_USD") or Decimal("0")
    if usd <= 0 or not user.is_verified:
        return None
    wallet = receiving_wallet(user)
    if Transaction.objects.filter(receiver_wallet__user=user, channel="DEMO CREDIT").exists():
        return None
    return deposit(user, wallet, wallet.currency.quantize(usd * wallet.currency.usd_rate), "DEMO CREDIT")
