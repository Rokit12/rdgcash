"""RDGCASH — Django settings.

Values that differ between environments are read from environment variables.
Defaults are safe for local development only.
"""
import os
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-change-me-in-production")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "rest_framework",
    "rest_framework.authtoken",
    "accounts",
    "wallet",
    "backoffice",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "wallet.context_processors.pending_requests",
                "wallet.context_processors.company",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}
# For production, switch to PostgreSQL (row-level locks via select_for_update
# are what keep concurrent transfers safe), e.g.:
# DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", ...}}

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# KYC documents are private: stored outside any public URL and served to staff
# by accounts.views.kyc_file. In production use a private S3/GCS bucket.
MEDIA_ROOT = BASE_DIR / "private_media"
MEDIA_URL = "/private-media-not-public/"
KYC_MAX_UPLOAD_MB = 5
KYC_ALLOWED_EXTENSIONS = [".jpg", ".jpeg", ".png", ".pdf"]

# Password-reset emails print to the console in development.
EMAIL_BACKEND = os.environ.get("DJANGO_EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = os.environ.get("DJANGO_DEFAULT_FROM_EMAIL", "RDGCASH <no-reply@rdgcash.example>")

# Company details shown on the About and legal pages.
COMPANY = {
    "name": "RDGCASH",
    "legal_name": os.environ.get("RDGCASH_LEGAL_NAME", "RDGCASH Limited"),
    "email": os.environ.get("RDGCASH_SUPPORT_EMAIL", "support@rdgcash.example"),
    "privacy_email": os.environ.get("RDGCASH_PRIVACY_EMAIL", "privacy@rdgcash.example"),
    "address": os.environ.get("RDGCASH_ADDRESS", "Registered office address to be confirmed"),
    "policies_updated": "24 November 2026",
    "legal_reviewed": os.environ.get("RDGCASH_LEGAL_REVIEWED", "0") == "1",
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
}

# ---- Live FX -----------------------------------------------------------------
# Providers: open_er_api (free, daily), openexchangerates, exchangerate_api, simulated.
# For true real-time rates use a paid plan (Open Exchange Rates refreshes every
# minute on paid tiers) and run `python manage.py run_fx_updater`.
RDGCASH_FX = {
    "PROVIDER": os.environ.get("FX_PROVIDER", "open_er_api"),
    "API_KEY": os.environ.get("FX_API_KEY", ""),
    "REFRESH_SECONDS": int(os.environ.get("FX_REFRESH_SECONDS", "60")),
    "TIMEOUT_SECONDS": 8,
}

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

# ---- RDGCASH business rules -------------------------------------------------
RDGCASH = {
    # Fee on cross-border transfers (sender and recipient in different regions).
    "CROSS_BORDER_FEE_PERCENT": Decimal("1.5"),
    # Fee on transfers inside the same region but in a different currency.
    "FX_FEE_PERCENT": Decimal("0.5"),
    # Same-currency, same-region transfers are free.
    "DOMESTIC_FEE_PERCENT": Decimal("0"),
    # Single-transaction limit, expressed in USD.
    "MAX_TRANSACTION_USD": Decimal("10000"),
    # Wallet created automatically at sign-up gets this demo top-up (dev only).
    "SIGNUP_DEMO_CREDIT_USD": Decimal("0"),
}

# Pages may be framed by this site only (e.g. device previews); other sites are blocked.
X_FRAME_OPTIONS = "SAMEORIGIN"
