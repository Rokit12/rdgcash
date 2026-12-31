from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from accounts.models import User

from . import services
from .models import Biller, LedgerEntry, PaymentRequest, Transaction, Wallet
from .services import PaymentError


class BaseCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_rdgcash", "--demo", stdout=open("/dev/null", "w"))
        from wallet.models import FXConfig
        FXConfig.objects.update(paused=True)  # fixed rates for exact assertions; FX tests unpause
        cls.john = User.objects.get(username="john")    # US, USD 2,540
        cls.mei = User.objects.get(username="mei")      # CN, CNY 18,000
        cls.amina = User.objects.get(username="amina")  # KE, KES 150,000
        cls.chidi = User.objects.get(username="chidi")  # NG, NGN

    def bal(self, user):
        return user.primary_wallet.balance


class TransferTests(BaseCase):
    def test_cross_border_usd_to_kes(self):
        txn = services.transfer(self.john, self.amina, Decimal("100"), self.john.primary_wallet)
        self.assertTrue(txn.cross_border)
        self.assertEqual(txn.fee, Decimal("1.50"))                     # 1.5%
        self.assertEqual(self.bal(self.john), Decimal("2438.50"))      # 2540 - 101.50
        self.assertEqual(txn.amount_received, Decimal("12920.00"))     # 100 * 129.20
        self.assertEqual(self.bal(self.amina), Decimal("162920.00"))

    def test_same_region_different_currency_fee(self):
        txn = services.transfer(self.amina, self.chidi, Decimal("1000"), self.amina.primary_wallet)
        self.assertFalse(txn.cross_border)
        self.assertEqual(txn.fee, Decimal("5.00"))  # 0.5%

    def test_ledger_balances(self):
        txn = services.transfer(self.mei, self.john, Decimal("710"), self.mei.primary_wallet)
        entries = LedgerEntry.objects.filter(transaction=txn)
        self.assertEqual(entries.count(), 2)
        self.assertEqual(txn.amount_received, Decimal("100.00"))

    def test_insufficient_balance_rolls_back(self):
        before = self.bal(self.john)
        with self.assertRaises(PaymentError):
            services.transfer(self.john, self.amina, Decimal("2540"), self.john.primary_wallet)  # + fee > balance
        self.assertEqual(self.bal(self.john), before)
        self.assertFalse(Transaction.objects.filter(kind="TRANSFER").exists())

    def test_limit(self):
        services.deposit(self.john, self.john.primary_wallet, Decimal("9000"), "CARD")
        with self.assertRaises(PaymentError):
            services.transfer(self.john, self.amina, Decimal("10001"), self.john.primary_wallet)

    def test_cannot_send_to_self_or_from_others_wallet(self):
        with self.assertRaises(PaymentError):
            services.transfer(self.john, self.john, Decimal("1"), self.john.primary_wallet)
        with self.assertRaises(PaymentError):
            services.transfer(self.john, self.amina, Decimal("1"), self.mei.primary_wallet)

    def test_find_user_by_phone_email_username(self):
        self.assertEqual(services.find_user("+254712000001"), self.amina)
        self.assertEqual(services.find_user("AMINA@demo.rdgcash.local"), self.amina)
        self.assertEqual(services.find_user("amina"), self.amina)
        self.assertIsNone(services.find_user("nobody"))


class PayAndRequestTests(BaseCase):
    def test_pay_chinese_supplier_from_kenya(self):
        supplier = Biller.objects.get(name="Guangzhou Textile Trading Co.")
        send = services.amount_to_send(Decimal("500"), self.amina.primary_wallet.currency, supplier.country.currency)
        txn = services.pay_bill(self.amina, supplier, send, self.amina.primary_wallet, "INV-42")
        self.assertEqual(txn.kind, Transaction.Kind.MERCHANT_PAYMENT)
        self.assertGreaterEqual(txn.amount_received, Decimal("500"))
        self.assertLess(txn.amount_received, Decimal("500.02"))
        self.assertTrue(txn.cross_border)

    def test_bill_requires_account(self):
        b = Biller.objects.get(name="Kenya Power Tokens")
        with self.assertRaises(PaymentError):
            services.pay_bill(self.amina, b, Decimal("100"), self.amina.primary_wallet, "  ")

    def test_request_paid_in_other_currency(self):
        req = services.create_request(self.amina, self.john, Decimal("6460"), "Stock")
        self.assertEqual(req.currency_id, "KES")
        services.pay_request(self.john, req, self.john.primary_wallet)
        req.refresh_from_db()
        self.assertEqual(req.status, PaymentRequest.Status.PAID)
        self.assertGreaterEqual(req.transaction.amount_received, Decimal("6460"))
        with self.assertRaises(PaymentError):
            services.pay_request(self.john, req, self.john.primary_wallet)

    def test_decline_and_cancel(self):
        r1 = services.create_request(self.amina, self.john, Decimal("10"))
        services.close_request(self.john, r1)
        self.assertEqual(r1.status, "DECLINED")
        r2 = services.create_request(self.amina, self.john, Decimal("10"))
        services.close_request(self.amina, r2)
        self.assertEqual(r2.status, "CANCELLED")

    def test_convert_and_withdraw(self):
        from .models import Currency
        txn = services.convert(self.john, self.john.primary_wallet, Currency.objects.get(code="CNY"), Decimal("100"))
        self.assertEqual(txn.amount_received, Decimal("710.00"))
        self.assertEqual(Wallet.objects.get(user=self.john, currency="CNY").balance, Decimal("710.00"))
        services.withdraw(self.john, self.john.primary_wallet, Decimal("100"), "BANK")
        self.assertEqual(self.bal(self.john), Decimal("2339.50"))


class WebAndApiTests(BaseCase):
    def test_pages_render(self):
        self.client.force_login(self.john)
        for name in ["dashboard", "send", "receive", "pay", "requests", "wallets", "transactions"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("pay_biller", args=[Biller.objects.first().pk])).status_code, 200)

    def test_send_two_step_flow(self):
        self.client.force_login(self.john)
        data = {"recipient": "amina", "wallet": self.john.primary_wallet.pk, "amount": "50", "note": "Hi"}
        r = self.client.post(reverse("send"), {**data, "step": "review"})
        self.assertContains(r, "6,460")              # amina receives KES 6,460
        self.assertEqual(self.bal(self.john), Decimal("2540"))
        token = r.context["quote"].lock_token
        self.assertTrue(token)
        # Without the lock token the payment is re-quoted, not executed
        r2 = self.client.post(reverse("send"), {**data, "step": "confirm"})
        self.assertContains(r2, "Rate locked for")
        self.assertEqual(self.bal(self.john), Decimal("2540"))
        r = self.client.post(reverse("send"), {**data, "step": "confirm", "lock_token": token})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.bal(self.john), Decimal("2489.25"))

    def test_signup_creates_home_wallet(self):
        r = self.client.post(reverse("signup"), {
            "first_name": "Kofi", "last_name": "Mensah", "username": "kofi", "email": "kofi@example.com",
            "phone": "+233200000001", "country": "GH", "password1": "Sup3r-secret-pw", "password2": "Sup3r-secret-pw", "accept_terms": "on",
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(User.objects.get(username="kofi").primary_wallet.currency_id, "GHS")

    def test_api(self):
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION="Token " + Token.objects.create(user=self.mei).key)
        w = self.mei.primary_wallet.pk
        q = c.post("/api/v1/quote/", {"recipient": "+2348030000001", "wallet": w, "amount": "100"}, format="json")
        self.assertEqual(q.status_code, 200, q.content)
        self.assertEqual(q.data["currency_received"], "NGN")
        s = c.post("/api/v1/send/", {"recipient": "chidi", "wallet": w, "amount": "100"}, format="json")
        self.assertEqual(s.status_code, 201, s.content)
        self.assertEqual(c.get("/api/v1/transactions/").data["count"], 2)  # opening deposit + send
        b = Biller.objects.get(name="Kenya Power Tokens")
        p = c.post("/api/v1/pay-bill/", {"biller": b.pk, "wallet": w, "account": "123", "amount": "1000"}, format="json")
        self.assertEqual(p.status_code, 201, p.content)
        bad = c.post("/api/v1/send/", {"recipient": "chidi", "wallet": w, "amount": "999999"}, format="json")
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(APIClient().get("/api/v1/wallets/").status_code, 401)
