from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from accounts.models import User

from . import fx, services
from .models import Currency, FXConfig, RateFetch, RateHistory, Transaction


def fake_provider(rates):
    return lambda key: (rates, timezone.now())


class FXTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_rdgcash", "--demo", stdout=open("/dev/null", "w"))

    def setUp(self):
        FXConfig.objects.update(paused=False, provider="open_er_api", markup_percent=0, quote_lock_seconds=30)
        self.john = User.objects.get(username="john")
        self.amina = User.objects.get(username="amina")

    def refresh_with(self, rates):
        with mock.patch.dict(fx.PROVIDERS, {"open_er_api": fake_provider(rates)}):
            return fx.refresh_rates(force=True)

    def test_refresh_updates_rates_and_history(self):
        f = self.refresh_with({"KES": 130.5, "CNY": 7.2, "USD": 1})
        self.assertTrue(f.ok)
        self.assertEqual(Currency.objects.get(code="KES").usd_rate, Decimal("130.5"))
        self.assertEqual(RateHistory.objects.filter(currency="KES").count(), 1)
        self.assertEqual(f.currencies_updated, 2)

    def test_quotes_use_the_newest_rate(self):
        q1 = services.get_quote(100, Currency.objects.get(code="USD"), Currency.objects.get(code="KES"), True, refresh=False)
        self.refresh_with({"KES": 140})
        q2 = services.get_quote(100, Currency.objects.get(code="USD"), Currency.objects.get(code="KES"), True, refresh=False)
        self.assertEqual(q1.amount_received, Decimal("12920.00"))
        self.assertEqual(q2.amount_received, Decimal("14000.00"))

    def test_auto_refresh_when_rates_are_older_than_interval(self):
        RateFetch.objects.update(fetched_at=timezone.now() - timedelta(minutes=5))
        with mock.patch.dict(fx.PROVIDERS, {"open_er_api": fake_provider({"KES": 131})}):
            txn = services.transfer(self.john, self.amina, Decimal("10"), self.john.primary_wallet)
        self.assertEqual(txn.rate, Decimal("131"))

    def test_failed_fetch_keeps_last_rates(self):
        def boom(key):
            raise OSError("network down")
        with mock.patch.dict(fx.PROVIDERS, {"open_er_api": boom}):
            f = fx.refresh_rates(force=True)
        self.assertFalse(f.ok)
        self.assertEqual(Currency.objects.get(code="KES").usd_rate, Decimal("129.2"))
        self.assertIn("network down", fx.status()["last_error"])

    def test_stale_rates_block_fx_payments_but_not_same_currency(self):
        RateFetch.objects.update(fetched_at=timezone.now() - timedelta(days=3))
        FXConfig.objects.update(paused=False, refresh_seconds=10**6)  # don't auto-refresh in this test
        with self.assertRaises(services.PaymentError):
            services.transfer(self.john, self.amina, Decimal("10"), self.john.primary_wallet)
        mei = User.objects.get(username="mei")
        other_cn = User.objects.create(username="li", email="li@x.com", phone="+8613900000009", country_id="CN")
        from accounts.models import KYCProfile
        KYCProfile.objects.create(user=mei, status="VERIFIED") if not hasattr(mei, "kyc") else None
        services.ensure_wallet(other_cn, Currency.objects.get(code="CNY"))
        services.transfer(mei, other_cn, Decimal("5"), mei.primary_wallet)  # CNY→CNY needs no rate

    def test_markup_applied(self):
        FXConfig.objects.update(markup_percent=Decimal("1"))
        q = services.get_quote(100, Currency.objects.get(code="USD"), Currency.objects.get(code="KES"), True, refresh=False)
        self.assertEqual(q.rate, Decimal("127.908"))
        self.assertEqual(q.mid_rate, Decimal("129.2"))

    def test_rate_lock_honoured_then_expires(self):
        usd, kes = Currency.objects.get(code="USD"), Currency.objects.get(code="KES")
        q = services.get_quote(Decimal("50"), usd, kes, True, refresh=False)
        self.refresh_with({"KES": 150})  # market moves after the customer reviewed
        RateFetch.objects.update(fetched_at=timezone.now())
        txn = services.transfer(self.john, self.amina, Decimal("50"), self.john.primary_wallet, lock_token=q.lock_token)
        self.assertEqual(txn.rate, Decimal("129.2"))  # got the rate they saw
        FXConfig.objects.update(quote_lock_seconds=1)
        q2 = services.get_quote(Decimal("50"), usd, Currency.objects.get(code="KES"), True, refresh=False)
        with mock.patch("wallet.fx.timezone.now", return_value=timezone.now() + timedelta(seconds=5)):
            with self.assertRaises(services.QuoteExpired) as e:
                services.transfer(self.john, self.amina, Decimal("50"), self.john.primary_wallet, lock_token=q2.lock_token)
        self.assertEqual(e.exception.quote.rate, Decimal("150"))
        self.assertEqual(Transaction.objects.filter(kind="TRANSFER").count(), 1)

    def test_tampered_lock_rejected(self):
        self.assertIsNone(fx.read_lock("garbage", "USD", "KES", Decimal("1")))

    def test_rates_api(self):
        r = self.client.get("/api/v1/rates/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["rates"]["KES"], "129.20000000")
        self.assertIn("age_seconds", r.json())

    def test_simulated_provider_moves_rates(self):
        FXConfig.objects.update(provider="simulated")
        before = Currency.objects.get(code="KES").usd_rate
        fx.refresh_rates(force=True)
        after = Currency.objects.get(code="KES").usd_rate
        self.assertNotEqual(before, after)
        self.assertLess(abs(after / before - 1), Decimal("0.002"))
