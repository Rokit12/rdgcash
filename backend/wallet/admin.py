from django.contrib import admin

from .models import Biller, Country, Currency, LedgerEntry, PaymentRequest, Transaction, Wallet


@admin.register(Currency)
class CurrencyAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "symbol", "usd_rate", "updated_at")
    list_editable = ("usd_rate",)


@admin.register(Country)
class CountryAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "region", "currency", "dial_code")
    list_filter = ("region",)


@admin.register(Wallet)
class WalletAdmin(admin.ModelAdmin):
    list_display = ("user", "currency", "balance", "is_primary")
    list_filter = ("currency",)
    search_fields = ("user__username", "user__phone")
    readonly_fields = ("balance",)  # balances change only through services / ledger


class LedgerInline(admin.TabularInline):
    model = LedgerEntry
    extra = 0
    can_delete = False
    readonly_fields = ("wallet", "amount", "balance_after", "created_at")


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ("reference", "kind", "status", "amount_sent", "currency_sent", "fee",
                    "amount_received", "currency_received", "cross_border", "created_at")
    list_filter = ("kind", "status", "cross_border", "currency_sent")
    search_fields = ("reference", "sender_wallet__user__username", "receiver_wallet__user__username")
    inlines = [LedgerInline]

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Biller)
class BillerAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "country", "owner", "is_active")
    list_filter = ("category", "country__region", "is_active")


@admin.register(PaymentRequest)
class PaymentRequestAdmin(admin.ModelAdmin):
    list_display = ("requester", "payer", "amount", "currency", "status", "created_at")
    list_filter = ("status",)
