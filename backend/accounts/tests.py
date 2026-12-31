import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from wallet import services
from wallet.services import PaymentError

from .models import KYCProfile, User

TMP = tempfile.mkdtemp()
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


def img(name="id.png"):
    return SimpleUploadedFile(name, PNG, content_type="image/png")


@override_settings(MEDIA_ROOT=TMP)
class KYCTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_rdgcash", "--demo", stdout=open("/dev/null", "w"))
        from wallet.models import FXConfig
        FXConfig.objects.update(paused=True)  # fixed rates for exact assertions; FX tests unpause

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def signup(self, username="kofi", **extra):
        data = {"first_name": "Kofi", "last_name": "Mensah", "username": username, "email": f"{username}@example.com",
                "phone": "+233200000001", "country": "GH", "password1": "Sup3r-secret-pw",
                "password2": "Sup3r-secret-pw", "accept_terms": "on", **extra}
        return self.client.post(reverse("signup"), data)

    def kyc_data(self, **over):
        d = {"legal_name": "Kofi Mensah", "date_of_birth": "1990-05-04", "nationality": "GH", "address_line": "12 Ring Road",
             "city": "Accra", "occupation": "Trader", "source_of_funds": "Business income", "id_type": "PASSPORT",
             "id_number": "G1234567", "id_expiry": (date.today() + timedelta(days=900)).isoformat(),
             "id_front": img(), "selfie": img("selfie.png"), "confirm": "on"}
        d.update(over)
        return d

    def test_signup_requires_terms(self):
        r = self.signup(accept_terms="")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.filter(username="kofi").exists())

    def test_full_kyc_flow(self):
        r = self.signup()
        self.assertRedirects(r, reverse("kyc"))
        kofi = User.objects.get(username="kofi")
        self.assertEqual(kofi.kyc_status, "UNVERIFIED")
        self.assertIsNotNone(kofi.accepted_terms_at)
        self.assertEqual(kofi.primary_wallet.currency_id, "GHS")

        # Unverified users can receive but not send or add money
        john = User.objects.get(username="john")
        services.transfer(john, kofi, Decimal("10"), john.primary_wallet)
        with self.assertRaises(PaymentError):
            services.transfer(kofi, john, Decimal("1"), kofi.primary_wallet)
        with self.assertRaises(PaymentError):
            services.deposit(kofi, kofi.primary_wallet, Decimal("1"), "CARD")

        r = self.client.post(reverse("kyc"), self.kyc_data())
        self.assertRedirects(r, reverse("kyc"))
        kofi.kyc.refresh_from_db()
        self.assertEqual(kofi.kyc.status, "PENDING")
        self.assertContains(self.client.get(reverse("kyc")), "under review")

        KYCProfile.objects.filter(user=kofi).update(status="VERIFIED")
        kofi = User.objects.get(username="kofi")
        services.transfer(kofi, john, Decimal("1"), kofi.primary_wallet)

    def test_kyc_validation(self):
        self.signup()
        r = self.client.post(reverse("kyc"), self.kyc_data(date_of_birth="2015-01-01", id_type="NATIONAL_ID",
                                                           id_front=SimpleUploadedFile("x.exe", b"MZ")))
        form = r.context["form"]
        self.assertIn("date_of_birth", form.errors)
        self.assertIn("id_back", form.errors)
        self.assertIn("id_front", form.errors)

    def test_documents_are_staff_only(self):
        self.signup()
        self.client.post(reverse("kyc"), self.kyc_data())
        pk = User.objects.get(username="kofi").kyc.pk
        url = reverse("kyc_file", args=[pk, "id_front"])
        self.assertEqual(self.client.get(url).status_code, 302)  # redirected to admin login
        User.objects.create_superuser("boss", "boss@x.com", "pw", phone="+10000000009", country_id="US")
        self.client.login(username="boss", password="pw")
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_public_pages(self):
        for name in ["home", "about", "privacy", "terms", "aml_policy", "cookies", "login", "signup", "password_reset"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_password_reset_email(self):
        self.client.post(reverse("password_reset"), {"email": "john@demo.rdgcash.local"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/accounts/reset/", mail.outbox[0].body)

    def test_api_register_and_kyc(self):
        c = APIClient()
        r = c.post("/api/v1/auth/register/", {"first_name": "Lin", "last_name": "Wu", "username": "lin", "email": "lin@x.com",
                   "phone": "+6591234567", "country": "SG", "password1": "Sup3r-secret-pw", "password2": "Sup3r-secret-pw",
                   "accept_terms": True}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        c.credentials(HTTP_AUTHORIZATION="Token " + r.data["token"])
        self.assertEqual(c.get("/api/v1/kyc/").data["status"], "UNVERIFIED")
        r = c.post("/api/v1/kyc/", self.kyc_data(nationality="SG"), format="multipart")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data["status"], "PENDING")
