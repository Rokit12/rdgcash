import os
from datetime import date

from django import forms
from django.conf import settings
from django.contrib.auth.forms import UserCreationForm
from django.urls import reverse
from django.utils.safestring import mark_safe

from wallet.models import Country

from .models import KYCProfile, User


class SignUpForm(UserCreationForm):
    country = forms.ModelChoiceField(
        queryset=Country.objects.select_related("currency").order_by("region", "name"),
        help_text="Your home wallet is opened in this country's currency.",
    )
    accept_terms = forms.BooleanField(required=True)

    class Meta:
        model = User
        fields = ["first_name", "last_name", "username", "email", "phone", "country", "is_merchant", "business_name"]
        labels = {"is_merchant": "This is a business / supplier account"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in ("first_name", "last_name"):
            self.fields[f].required = True
        self.fields["accept_terms"].label = mark_safe(
            f'I am 18 or older and agree to the <a href="{reverse("terms")}" target="_blank">Terms of Service</a> '
            f'and <a href="{reverse("privacy")}" target="_blank">Privacy Policy</a>')

    def clean_phone(self):
        phone = self.cleaned_data["phone"].replace(" ", "")
        if not phone.startswith("+") or not phone[1:].isdigit() or not 8 <= len(phone) <= 16:
            raise forms.ValidationError("Use international format, e.g. +254712345678.")
        return phone

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def clean(self):
        data = super().clean()
        if data.get("is_merchant") and not data.get("business_name"):
            self.add_error("business_name", "Business name is required for business accounts.")
        return data


def validate_upload(f):
    if not f:
        return f
    ext = os.path.splitext(f.name)[1].lower()
    if ext not in settings.KYC_ALLOWED_EXTENSIONS:
        raise forms.ValidationError("Upload a JPG, PNG or PDF file.")
    if f.size > settings.KYC_MAX_UPLOAD_MB * 1024 * 1024:
        raise forms.ValidationError(f"Files must be {settings.KYC_MAX_UPLOAD_MB} MB or smaller.")
    return f


DATE = forms.DateInput(attrs={"type": "date"})


class KYCForm(forms.ModelForm):
    confirm = forms.BooleanField(required=True, label="I confirm these details are true and the documents are mine")

    class Meta:
        model = KYCProfile
        fields = ["legal_name", "date_of_birth", "nationality", "address_line", "city", "occupation",
                  "source_of_funds", "id_type", "id_number", "id_expiry", "id_front", "id_back", "selfie",
                  "business_registration_number", "business_document"]
        widgets = {"date_of_birth": DATE, "id_expiry": DATE}
        labels = {
            "legal_name": "Full legal name (as on your ID)",
            "id_type": "ID type",
            "id_number": "ID number",
            "id_expiry": "ID expiry date",
            "address_line": "Home address",
            "id_front": "Photo of ID (front)",
            "id_back": "Photo of ID (back)",
            "selfie": "Selfie holding your ID",
            "source_of_funds": "Main source of funds",
            "business_registration_number": "Business registration number",
            "business_document": "Certificate of incorporation / business licence",
        }
        help_texts = {"id_back": "Not needed for passports.", "selfie": "Your face and the ID must both be clear."}

    REQUIRED = ["legal_name", "date_of_birth", "nationality", "address_line", "city", "occupation",
                "source_of_funds", "id_type", "id_number", "id_expiry", "id_front", "selfie"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        for name in self.REQUIRED:
            self.fields[name].required = True
        if user is not None and not user.is_merchant:
            del self.fields["business_registration_number"]
            del self.fields["business_document"]
        elif user is not None:
            self.fields["business_registration_number"].required = True
            self.fields["business_document"].required = True
        self.fields["source_of_funds"].widget = forms.Select(choices=[("", "Choose…")] + [
            (x, x) for x in ["Salary / employment", "Business income", "Savings", "Family support / remittances",
                             "Pension", "Investments", "Other"]])

    def clean_date_of_birth(self):
        dob = self.cleaned_data["date_of_birth"]
        today = date.today()
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        if age < 18:
            raise forms.ValidationError("You must be 18 or older to use RDGCASH.")
        if age > 120:
            raise forms.ValidationError("Check your date of birth.")
        return dob

    def clean_id_expiry(self):
        exp = self.cleaned_data["id_expiry"]
        if exp <= date.today():
            raise forms.ValidationError("This ID has expired. Use a valid document.")
        return exp

    def clean(self):
        data = super().clean()
        for f in ("id_front", "id_back", "selfie", "business_document"):
            if f in self.fields:
                try:
                    validate_upload(data.get(f))
                except forms.ValidationError as e:
                    self.add_error(f, e)
        if data.get("id_type") and data["id_type"] != KYCProfile.IdType.PASSPORT and not data.get("id_back"):
            self.add_error("id_back", "Upload the back of your ID card or licence.")
        return data
