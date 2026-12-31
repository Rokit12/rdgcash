from decimal import Decimal

from rest_framework import serializers

from .models import Biller, Country, Currency, PaymentRequest, Transaction, Wallet


class CurrencySerializer(serializers.ModelSerializer):
    class Meta:
        model = Currency
        fields = ["code", "name", "symbol", "decimals", "usd_rate", "updated_at"]


class CountrySerializer(serializers.ModelSerializer):
    class Meta:
        model = Country
        fields = ["code", "name", "region", "currency", "dial_code", "flag"]


class WalletSerializer(serializers.ModelSerializer):
    class Meta:
        model = Wallet
        fields = ["id", "currency", "balance", "is_primary", "created_at"]


class TransactionSerializer(serializers.ModelSerializer):
    sender = serializers.CharField(source="sender_wallet.user.username", default=None, read_only=True)
    receiver = serializers.CharField(source="receiver_wallet.user.username", default=None, read_only=True)
    biller = serializers.CharField(source="biller.name", default=None, read_only=True)

    class Meta:
        model = Transaction
        fields = ["reference", "kind", "status", "sender", "receiver", "amount_sent", "currency_sent", "fee",
                  "amount_received", "currency_received", "rate", "cross_border", "biller", "bill_account",
                  "channel", "note", "created_at"]


class BillerSerializer(serializers.ModelSerializer):
    currency = serializers.CharField(source="country.currency_id", read_only=True)
    region = serializers.CharField(source="country.region", read_only=True)

    class Meta:
        model = Biller
        fields = ["id", "name", "category", "country", "region", "currency", "account_label"]


class PaymentRequestSerializer(serializers.ModelSerializer):
    requester = serializers.CharField(source="requester.username", read_only=True)
    payer = serializers.CharField(source="payer.username", read_only=True)

    class Meta:
        model = PaymentRequest
        fields = ["id", "requester", "payer", "amount", "currency", "note", "status", "transaction", "created_at"]


_amount = lambda: serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))  # noqa: E731


class SendInput(serializers.Serializer):
    recipient = serializers.CharField(help_text="Phone, email or username")
    wallet = serializers.IntegerField(help_text="Source wallet id")
    amount = _amount()
    note = serializers.CharField(required=False, allow_blank=True, max_length=140)


class BillInput(serializers.Serializer):
    biller = serializers.IntegerField()
    wallet = serializers.IntegerField()
    account = serializers.CharField(max_length=64)
    amount = _amount()


class RequestInput(serializers.Serializer):
    payer = serializers.CharField()
    amount = _amount()
    note = serializers.CharField(required=False, allow_blank=True, max_length=140)


class DepositInput(serializers.Serializer):
    wallet = serializers.IntegerField()
    amount = _amount()
    channel = serializers.CharField(max_length=32)


class PayRequestInput(serializers.Serializer):
    wallet = serializers.IntegerField()
