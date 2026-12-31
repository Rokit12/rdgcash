from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import AdminAction, KYCProfile, User
from wallet import services
from wallet.models import FXConfig

import tempfile
TMP = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=TMP)
class BackofficeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_rdgcash", "--demo", "--history", stdout=open("/dev/null", "w"))
        FXConfig.objects.update(paused=True)

    def login(self, who):
        self.client.login(username=who, password=f"rdgcash-{who}-2026")

    def test_customers_cannot_open_dashboard(self):
        self.assertRedirects(self.client.get(reverse("bo_overview")), reverse("bo_login") + "?next=/staff/")
        self.client.login(username="john", password="rdgcash-demo-2026")
        self.assertEqual(self.client.get(reverse("bo_overview")).status_code, 302)

    def test_admin_pages(self):
        self.login("admin")
        for name in ["bo_overview", "bo_kyc", "bo_users", "bo_transactions", "bo_fx", "bo_billers", "bo_audit"]:
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 200, name)
        r = self.client.get(reverse("bo_overview"))
        self.assertGreater(r.context["kpi"]["vol30"], 0)
        self.assertGreaterEqual(r.context["kpi"]["pending_kyc"], 4)
        u = User.objects.get(username="john")
        self.assertEqual(self.client.get(reverse("bo_user", args=[u.pk])).status_code, 200)
        p = KYCProfile.objects.filter(status="PENDING").first()
        self.assertEqual(self.client.get(reverse("bo_kyc_detail", args=[p.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("kyc_file", args=[p.pk, "id_front"])).status_code, 200)
        csv = self.client.get(reverse("bo_transactions") + "?export=csv")
        self.assertTrue(csv.content.decode().startswith("reference,"))

    def test_compliance_approves_kyc_but_cannot_change_fx(self):
        self.login("compliance")
        p = KYCProfile.objects.filter(status="PENDING").first()
        self.client.post(reverse("bo_kyc_detail", args=[p.pk]), {"action": "approve"})
        p.refresh_from_db()
        self.assertEqual(p.status, "VERIFIED")
        self.assertTrue(AdminAction.objects.filter(action="kyc_approve", target=p.user.username).exists())
        r = self.client.post(reverse("bo_fx"), {"action": "refresh"})
        self.assertEqual(r.status_code, 403)

    def test_reject_needs_reason(self):
        self.login("compliance")
        p = KYCProfile.objects.filter(status="PENDING").first()
        self.client.post(reverse("bo_kyc_detail", args=[p.pk]), {"action": "reject", "reason": ""})
        p.refresh_from_db()
        self.assertEqual(p.status, "PENDING")
        self.client.post(reverse("bo_kyc_detail", args=[p.pk]), {"action": "reject", "reason": "Blurry ID"})
        p.refresh_from_db()
        self.assertEqual((p.status, p.rejection_reason), ("REJECTED", "Blurry ID"))

    def test_freeze_blocks_outgoing(self):
        self.login("admin")
        john, amina = User.objects.get(username="john"), User.objects.get(username="amina")
        self.client.post(reverse("bo_user", args=[john.pk]), {"action": "freeze", "reason": "Fraud check"})
        john.refresh_from_db()
        self.assertTrue(john.is_frozen)
        with self.assertRaises(services.PaymentError):
            services.transfer(john, amina, Decimal("5"), john.primary_wallet)
        services.transfer(amina, john, Decimal("100"), amina.primary_wallet)  # can still receive
        self.client.post(reverse("bo_user", args=[john.pk]), {"action": "unfreeze"})
        john.refresh_from_db()
        services.transfer(john, amina, Decimal("5"), john.primary_wallet)

    def test_fx_settings_saved_and_logged(self):
        self.login("admin")
        r = self.client.post(reverse("bo_fx"), {"provider": "simulated", "refresh_seconds": 15, "quote_lock_seconds": 45,
                                                "markup_percent": "0.75", "max_stale_minutes": 60})
        self.assertEqual(r.status_code, 302)
        cfg = FXConfig.get()
        self.assertEqual((cfg.provider, cfg.refresh_seconds, cfg.markup_percent, cfg.paused), ("simulated", 15, Decimal("0.75"), False))
        self.client.post(reverse("bo_fx"), {"action": "refresh"})
        self.assertTrue(AdminAction.objects.filter(action="fx_refresh").exists())

    def test_biller_toggle_and_add(self):
        self.login("admin")
        from wallet.models import Biller
        b = Biller.objects.first()
        self.client.post(reverse("bo_billers"), {"toggle": b.pk})
        b.refresh_from_db()
        self.assertFalse(b.is_active)
        self.client.post(reverse("bo_billers"), {"name": "Abuja Water Board", "category": "WATER", "country": "NG",
                                                 "account_label": "Account number"})
        self.assertTrue(Biller.objects.filter(name="Abuja Water Board", owner__kyc__status="VERIFIED").exists())
