"""REST API for mobile apps and partners. Auth: `Authorization: Token <key>`."""
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.authtoken.views import obtain_auth_token  # noqa: F401  (re-exported in urls)
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response

from . import serializers as s
from . import services
from .models import Biller, Country, Currency, PaymentRequest, Transaction, Wallet
from .services import PaymentError


def _err(e):
    return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)


def _wallet(user, pk):
    return get_object_or_404(Wallet.objects.select_related("currency"), pk=pk, user=user)


class CurrencyViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Currency.objects.all()
    serializer_class = s.CurrencySerializer
    permission_classes = [permissions.AllowAny]
    pagination_class = None


class CountryViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Country.objects.all()
    serializer_class = s.CountrySerializer
    permission_classes = [permissions.AllowAny]
    pagination_class = None


class BillerViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = s.BillerSerializer

    def get_queryset(self):
        qs = Biller.objects.filter(is_active=True).select_related("country")
        for param, field in (("region", "country__region"), ("country", "country_id"), ("category", "category")):
            if v := self.request.query_params.get(param):
                qs = qs.filter(**{field: v.upper()})
        return qs


class WalletViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = s.WalletSerializer

    def get_queryset(self):
        return self.request.user.wallets.all()


class TransactionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = s.TransactionSerializer
    lookup_field = "reference"

    def get_queryset(self):
        u = self.request.user
        return (Transaction.objects.filter(Q(sender_wallet__user=u) | Q(receiver_wallet__user=u))
                .select_related("sender_wallet__user", "receiver_wallet__user", "biller").distinct())


class PaymentRequestViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = s.PaymentRequestSerializer

    def get_queryset(self):
        u = self.request.user
        return PaymentRequest.objects.filter(Q(payer=u) | Q(requester=u)).select_related("payer", "requester")

    def create(self, request):
        data = s.RequestInput(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        try:
            r = services.create_request(request.user, services.find_user(d["payer"]), d["amount"], d.get("note", ""))
        except PaymentError as e:
            return _err(e)
        return Response(s.PaymentRequestSerializer(r).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        data = s.PayRequestInput(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            txn = services.pay_request(request.user, self.get_object(), _wallet(request.user, data.validated_data["wallet"]))
        except PaymentError as e:
            return _err(e)
        return Response(s.TransactionSerializer(txn).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        try:
            r = services.close_request(request.user, self.get_object())
        except PaymentError as e:
            return _err(e)
        return Response(s.PaymentRequestSerializer(r).data)


def _resolve_recipient(user, identifier):
    recipient = services.find_user(identifier)
    if recipient is None:
        raise PaymentError("No RDGCASH user found with that phone, email or username.")
    if recipient == user:
        raise PaymentError("You cannot send money to yourself.")
    return recipient


@api_view(["POST"])
def quote(request):
    """Preview fee, FX rate and amount received without moving money."""
    data = s.SendInput(data=request.data)
    data.is_valid(raise_exception=True)
    d = data.validated_data
    try:
        recipient = _resolve_recipient(request.user, d["recipient"])
        w = _wallet(request.user, d["wallet"])
        q = services.get_quote(d["amount"], w.currency, services.receiving_wallet(recipient).currency,
                               cross_border=request.user.region != recipient.region)
    except PaymentError as e:
        return _err(e)
    return Response({**q.as_dict(), "recipient": recipient.display_name})


@api_view(["POST"])
def send(request):
    data = s.SendInput(data=request.data)
    data.is_valid(raise_exception=True)
    d = data.validated_data
    try:
        recipient = _resolve_recipient(request.user, d["recipient"])
        txn = services.transfer(request.user, recipient, d["amount"], _wallet(request.user, d["wallet"]),
                                note=d.get("note", ""))
    except PaymentError as e:
        return _err(e)
    return Response(s.TransactionSerializer(txn).data, status=status.HTTP_201_CREATED)


@api_view(["POST"])
def pay_bill(request):
    """`amount` is in the biller's currency."""
    data = s.BillInput(data=request.data)
    data.is_valid(raise_exception=True)
    d = data.validated_data
    biller = get_object_or_404(Biller.objects.select_related("owner"), pk=d["biller"], is_active=True)
    w = _wallet(request.user, d["wallet"])
    try:
        send_amount = services.amount_to_send(d["amount"], w.currency, services.receiving_wallet(biller.owner).currency)
        txn = services.pay_bill(request.user, biller, send_amount, w, d["account"])
    except PaymentError as e:
        return _err(e)
    return Response(s.TransactionSerializer(txn).data, status=status.HTTP_201_CREATED)


@api_view(["POST"])
def deposit(request):
    data = s.DepositInput(data=request.data)
    data.is_valid(raise_exception=True)
    d = data.validated_data
    try:
        txn = services.deposit(request.user, _wallet(request.user, d["wallet"]), d["amount"], d["channel"])
    except PaymentError as e:
        return _err(e)
    return Response(s.TransactionSerializer(txn).data, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def rates(request):
    """Live mid-market rates (units per 1 USD) plus feed status. Polled by the web app."""
    from . import fx
    fx.ensure_fresh()
    st = fx.status()
    currencies = list(Currency.objects.all())
    return Response({
        "base": "USD",
        "rates": {c.code: str(c.usd_rate) for c in currencies},
        "change_24h_pct": {c.code: (round(float(ch), 3) if (ch := fx.change_24h(c)) is not None else None)
                           for c in currencies},
        "markup_percent": str(st["markup_percent"]),
        "provider": st["provider"],
        "provider_label": st["provider_label"],
        "simulated": st["simulated"],
        "paused": st["paused"],
        "stale": st["stale"],
        "updated_at": st["last_success"],
        "age_seconds": st["age_seconds"],
        "poll_seconds": max(3, min(10, st["refresh_seconds"])),
        "quote_lock_seconds": st["quote_lock_seconds"],
    })


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def me(request):
    u = request.user
    return Response({
        "username": u.username, "name": u.display_name, "email": u.email, "phone": u.phone,
        "country": u.country_id, "region": u.region, "is_merchant": u.is_merchant, "kyc_status": u.kyc_status,
        "wallets": s.WalletSerializer(u.wallets.all(), many=True).data,
    })
