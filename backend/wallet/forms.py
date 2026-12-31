from decimal import Decimal

from django import forms

from .models import Currency, Wallet

DEPOSIT_CHANNELS = [
    ("CARD", "Debit / credit card"),
    ("BANK", "Bank transfer"),
    ("MPESA", "M-Pesa"),
    ("MTN_MOMO", "MTN Mobile Money"),
    ("ALIPAY", "Alipay"),
    ("UPI", "UPI"),
    ("ACH", "ACH (US)"),
]


class WalletChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, w):
        return f"{w.currency_id} wallet — {w.currency.symbol}{w.balance:,}"


class _UserWalletMixin:
    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["wallet"].queryset = Wallet.objects.filter(user=user).select_related("currency")
        if user and user.primary_wallet:
            self.fields["wallet"].initial = user.primary_wallet.pk


amount_field = lambda label="Amount": forms.DecimalField(  # noqa: E731
    label=label, max_digits=18, decimal_places=2, min_value=Decimal("0.01"),
    widget=forms.NumberInput(attrs={"step": "0.01", "placeholder": "0.00", "inputmode": "decimal"}),
)


class SendForm(_UserWalletMixin, forms.Form):
    recipient = forms.CharField(label="Recipient", max_length=120,
                                widget=forms.TextInput(attrs={"placeholder": "Phone (+254…), email or username"}))
    wallet = WalletChoiceField(queryset=Wallet.objects.none(), label="Send from")
    amount = amount_field("Amount (in the currency you send)")
    note = forms.CharField(max_length=140, required=False, widget=forms.TextInput(attrs={"placeholder": "What's it for? (optional)"}))


class RequestForm(forms.Form):
    payer = forms.CharField(label="Request from", max_length=120,
                            widget=forms.TextInput(attrs={"placeholder": "Phone, email or username"}))
    amount = amount_field()
    note = forms.CharField(max_length=140, required=False)


class DepositForm(_UserWalletMixin, forms.Form):
    wallet = WalletChoiceField(queryset=Wallet.objects.none(), label="Into wallet")
    amount = amount_field()
    channel = forms.ChoiceField(choices=DEPOSIT_CHANNELS, label="Pay with")


class WithdrawForm(DepositForm):
    channel = forms.ChoiceField(choices=[c for c in DEPOSIT_CHANNELS if c[0] != "CARD"], label="Withdraw to")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["wallet"].label = "From wallet"


class BillPayForm(_UserWalletMixin, forms.Form):
    account = forms.CharField(max_length=64)
    amount = amount_field()
    wallet = WalletChoiceField(queryset=Wallet.objects.none(), label="Pay from")

    def __init__(self, *args, biller=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].label = biller.account_label
        self.fields["amount"].label = f"Amount ({biller.country.currency_id})"


class ConvertForm(_UserWalletMixin, forms.Form):
    wallet = WalletChoiceField(queryset=Wallet.objects.none(), label="From wallet")
    to_currency = forms.ModelChoiceField(queryset=Currency.objects.all(), label="To currency")
    amount = amount_field()


class OpenWalletForm(forms.Form):
    currency = forms.ModelChoiceField(queryset=Currency.objects.all())
