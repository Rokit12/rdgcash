"""RDGCASH — Django settings.

Values that differ between environments are read from environment variables.
Defaults are safe for local development only.
"""
import os
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Vercel sets VERCEL=1 in builds and functions.
ON_VERCEL = bool(os.environ.get("VERCEL"))
# Demo mode (default): demo customers, demo staff logins and a demo credit for new customers.
# Set RDGCASH_MODE=production before real customers use the app.
DEMO_MODE = os.environ.get("RDGCASH_MODE", "demo") != "production"

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-change-me-in-production")
# Debug pages are on locally and OFF on Vercel unless DJANGO_DEBUG=1 is set explicitly.
DEBUG = os.environ.get("DJANGO_DEBUG", "0" if ON_VERCEL else "1") == "1"

ALLOWED_HOSTS = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
if ON_VERCEL:
    ALLOWED_HOSTS += [".vercel.app"]
    CSRF_TRUSTED_ORIGINS += ["https://*.vercel.app"]
    for var in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
        if os.environ.get(var):
            ALLOWED_HOSTS.append(os.environ[var])
    # Vercel terminates HTTPS at its edge and forwards the original scheme.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True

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

# Database
# - DATABASE_URL set (e.g. Vercel Postgres / Neon / Supabase): PostgreSQL. Use this for real data.
# - On Vercel without DATABASE_URL: a demo SQLite database in /tmp, copied at startup
#   from the one built during deployment (see build.py). It resets on every deploy and
#   cold start, and separate function instances do not share it, so it is for demos only.
# - Locally: db.sqlite3 next to manage.py.
if os.environ.get("DATABASE_URL"):
    import dj_database_url

    DATABASES = {"default": dj_database_url.parse(os.environ["DATABASE_URL"], conn_max_age=60, conn_health_checks=True)}
elif ON_VERCEL and not os.environ.get("RDGCASH_BUILDING"):
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "/tmp/rdgcash-demo.sqlite3"}}
elif os.environ.get("RDGCASH_BUILDING"):
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "demo_db" / "demo.sqlite3"}}
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
DEMO_DB_TEMPLATE = BASE_DIR / "demo_db" / "demo.sqlite3"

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
if os.environ.get("RDGCASH_BUILDING"):
    MEDIA_ROOT = BASE_DIR / "demo_db" / "media"       # bundled with the demo database
elif ON_VERCEL:
    MEDIA_ROOT = Path("/tmp/private_media")            # writable; ephemeral (use S3 etc. for real KYC files)
else:
    MEDIA_ROOT = BASE_DIR / "private_media"
MEDIA_URL = "/private-media-not-public/"
# Private cloud storage for KYC documents (recommended on Vercel): Amazon S3 or any
# S3-compatible store such as Cloudflare R2. Files stay private and are only served
# to staff through accounts.views.kyc_file.
if os.environ.get("KYC_S3_BUCKET"):
    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "bucket_name": os.environ["KYC_S3_BUCKET"],
                "access_key": os.environ.get("KYC_S3_ACCESS_KEY_ID"),
                "secret_key": os.environ.get("KYC_S3_SECRET_ACCESS_KEY"),
                "region_name": os.environ.get("KYC_S3_REGION") or None,
                "endpoint_url": os.environ.get("KYC_S3_ENDPOINT_URL") or None,  # e.g. R2: https://<account>.r2.cloudflarestorage.com
                "default_acl": None,
                "querystring_auth": True,
                "file_overwrite": False,
                "location": "kyc-private",
            },
        },
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
elif ON_VERCEL and os.environ.get("DATABASE_URL"):
    # No bucket configured: keep documents in the shared database so every instance sees them.
    STORAGES = {
        "default": {"BACKEND": "accounts.dbstorage.DatabaseStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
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
    # Store listings: leave empty until the apps are published ("coming soon" is shown).
    "app_store_url": os.environ.get("RDGCASH_APP_STORE_URL", ""),
    "play_store_url": os.environ.get("RDGCASH_PLAY_STORE_URL", ""),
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
    # Demo money credited once when staff approve a customer's KYC, so new demo accounts can
    # send to each other. USD 500 by default on Vercel in demo mode; always 0 when
    # RDGCASH_MODE=production (enforced below). Override with RDGCASH_DEMO_CREDIT_USD.
    "SIGNUP_DEMO_CREDIT_USD": Decimal(os.environ.get(
        "RDGCASH_DEMO_CREDIT_USD", "500" if ON_VERCEL and DEMO_MODE else "0")),
}

# Pages may be framed by this site only (e.g. device previews); other sites are blocked.
X_FRAME_OPTIONS = "SAMEORIGIN"

if not DEMO_MODE:
    RDGCASH["SIGNUP_DEMO_CREDIT_USD"] = Decimal("0")  # never give demo money to real customers
