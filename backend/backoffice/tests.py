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


@override_settings(MEDIA_ROOT=TMP)
class StaffLoginTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_rdgcash", "--demo", stdout=open("/dev/null", "w"))
        FXConfig.objects.update(paused=True)

    def test_admin_creates_compliance_login_with_generated_password(self):
        self.client.login(username="admin", password="rdgcash-admin-2026")
        r = self.client.post(reverse("bo_staff"), {"action": "create", "username": "grace", "first_name": "Grace",
                                                   "email": "grace@rdgcash.com", "role": "COMPLIANCE", "password": ""},
                             follow=True)
        msg = [str(m) for m in r.context["messages"]][0]
        pw = msg.split(": ")[-1]
        u = User.objects.get(username="grace")
        self.assertTrue(u.is_staff and not u.is_superuser and u.groups.filter(name="Compliance").exists())
        self.assertTrue(self.client.login(username="grace", password=pw))
        self.assertEqual(self.client.get(reverse("bo_kyc")).status_code, 200)
        self.assertEqual(self.client.get(reverse("bo_staff")).status_code, 403)  # only administrators manage logins

    def test_weak_password_rejected_and_self_protection(self):
        self.client.login(username="admin", password="rdgcash-admin-2026")
        self.client.post(reverse("bo_staff"), {"action": "create", "username": "bob", "first_name": "Bob",
                                               "email": "bob@rdgcash.com", "role": "ADMIN", "password": "password"})
        self.assertFalse(User.objects.filter(username="bob").exists())
        me = User.objects.get(username="admin")
        self.client.post(reverse("bo_staff"), {"action": "deactivate", "user": me.pk})
        me.refresh_from_db()
        self.assertTrue(me.is_active)

    def test_reset_and_deactivate(self):
        self.client.login(username="admin", password="rdgcash-admin-2026")
        c = User.objects.get(username="compliance")
        self.client.post(reverse("bo_staff"), {"action": "deactivate", "user": c.pk})
        self.assertFalse(self.client.login(username="compliance", password="rdgcash-compliance-2026"))
        self.assertTrue(AdminAction.objects.filter(action="staff_deactivate").exists())

    def test_command_and_env_bootstrap(self):
        from io import StringIO
        out = StringIO()
        call_command("create_staff", "ops", "--email", "ops@rdgcash.com", "--role", "VIEWER", stdout=out)
        self.assertIn("Password (shown once)", out.getvalue())
        self.assertFalse(User.objects.get(username="ops").is_superuser)
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"RDGCASH_ADMIN_USERNAME": "owner", "RDGCASH_ADMIN_PASSWORD": "Vq8-lake-Orbit-52",
                                          "RDGCASH_DEMO_STAFF": "0"}):
            call_command("seed_rdgcash", "--demo", stdout=StringIO())
        self.assertTrue(self.client.login(username="owner", password="Vq8-lake-Orbit-52"))
        self.assertFalse(User.objects.get(username="admin").is_active)  # public demo logins switched off


@override_settings(MEDIA_ROOT=TMP)
class RecentActivityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_rdgcash", "--demo", "--history", stdout=open("/dev/null", "w"))
        FXConfig.objects.update(paused=True)

    def test_new_signup_shows_everywhere(self):
        self.client.post(reverse("signup"), {
            "first_name": "Kofi", "last_name": "Mensah", "username": "kofi", "email": "kofi@example.com",
            "phone": "+233200000001", "country": "GH", "password1": "Sup3r-secret-pw", "password2": "Sup3r-secret-pw",
            "accept_terms": "on"})
        self.client.logout()
        self.client.login(username="compliance", password="rdgcash-compliance-2026")
        r = self.client.get(reverse("bo_overview"))
        self.assertEqual(r.context["recent_signups"][0].username, "kofi")
        self.assertContains(r, "Recent registrations")
        self.assertGreaterEqual(r.context["signups_today"], 1)
        r = self.client.get(reverse("bo_users") + "?joined=1")
        self.assertIn("kofi", [u.username for u in r.context["page"]])
        self.assertNotIn("marcus.reed", [u.username for u in r.context["page"]])  # joined days ago
        r = self.client.get(reverse("bo_kyc") + "?status=")
        subs = [p.submitted_at for p in r.context["page"] if p.submitted_at]
        self.assertEqual(subs, sorted(subs, reverse=True))
        self.assertContains(self.client.get(reverse("bo_overview")), "Recent KYC submissions")


@override_settings(MEDIA_ROOT=TMP)
class DemoCreditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_rdgcash", "--demo", stdout=open("/dev/null", "w"))
        FXConfig.objects.update(paused=True)

    def _signup(self, username, country, phone):
        from django.test import Client
        c = Client()
        c.post(reverse("signup"), {"first_name": username.title(), "last_name": "Demo", "username": username,
                                   "email": f"{username}@example.com", "phone": phone, "country": country,
                                   "password1": "Sup3r-secret-pw", "password2": "Sup3r-secret-pw", "accept_terms": "on"})
        KYCProfile.objects.filter(user__username=username).update(status="PENDING")
        return User.objects.get(username=username)

    def test_new_demo_accounts_can_send_to_each_other(self):
        from wallet.services import RULES
        with self.settings():
            RULES["SIGNUP_DEMO_CREDIT_USD"] = Decimal("500")
            try:
                kofi, wanjiku = self._signup("kofi", "GH", "+233200000001"), self._signup("wanjiku", "KE", "+254700000009")
                self.client.login(username="compliance", password="rdgcash-compliance-2026")
                for u in (kofi, wanjiku):
                    self.client.post(reverse("bo_kyc_detail", args=[u.kyc.pk]), {"action": "approve"})
                kofi.refresh_from_db(); wanjiku.refresh_from_db()
                self.assertEqual(kofi.primary_wallet.balance, Decimal("5600.00"))   # USD 500 in GHS
                self.client.post(reverse("bo_kyc_detail", args=[kofi.kyc.pk]), {"action": "approve"})  # no double credit
                self.assertEqual(User.objects.get(username="kofi").primary_wallet.balance, Decimal("5600.00"))
                txn = services.transfer(kofi, wanjiku, Decimal("1000"), kofi.primary_wallet)
                self.assertGreater(txn.amount_received, 0)
                services.transfer(wanjiku, kofi, Decimal("5000"), User.objects.get(username="wanjiku").primary_wallet)
            finally:
                RULES["SIGNUP_DEMO_CREDIT_USD"] = Decimal("0")

    def test_no_credit_when_disabled(self):
        kofi = self._signup("kofi", "GH", "+233200000001")
        self.client.login(username="compliance", password="rdgcash-compliance-2026")
        self.client.post(reverse("bo_kyc_detail", args=[kofi.kyc.pk]), {"action": "approve"})
        self.assertEqual(User.objects.get(username="kofi").primary_wallet.balance, Decimal("0"))
