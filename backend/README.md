# RDGCASH — Send · Receive · Pay across America, Asia and Africa

A Django app with multi-currency wallets, cross-border transfers with live FX
quotes, bill and supplier payments, money requests, and a REST API for mobile.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_rdgcash --demo --history   # reference data, demo customers, staff logins, 30 days of activity
python manage.py runserver
python manage.py run_fx_updater                   # in a second terminal: keeps exchange rates live
```

Open http://127.0.0.1:8000. Demo logins (password `rdgcash-demo-2026`):

| User   | Country       | Wallet      |
|--------|---------------|-------------|
| john   | United States | USD 2,540   |
| mei    | China         | CNY 18,000  |
| amina  | Kenya         | KES 150,000 |
| chidi  | Nigeria       | NGN 2.5M    |
| priya  | India         | INR 120,000 |

**Staff admin dashboard:** http://127.0.0.1:8000/staff/

| Login | Password | Access |
|---|---|---|
| `admin` | `rdgcash-admin-2026` | Everything (superuser) |
| `compliance` | `rdgcash-compliance-2026` | KYC review, customers, freeze/unfreeze; read-only elsewhere |

⚠️ These are demo credentials. Delete them or change the passwords before going live.

Run tests: `python manage.py test`

## Admin logins

- **In the dashboard:** sign in as an administrator, then go to **Staff → Staff logins**. You can create logins with one of three roles, reset passwords, change roles and deactivate people. Each login gets a strong generated password unless you type one, and the generated password is shown only once. Every change is recorded in the audit log.
  - **Administrator:** everything.
  - **Compliance:** KYC review and customers.
  - **Viewer:** read-only.
- **From the command line:** `python manage.py create_staff ada --email ada@yourco.com --role ADMIN` (roles: `ADMIN`, `COMPLIANCE`, `VIEWER`).
- **On Vercel or other hosts without a shell:** set `RDGCASH_ADMIN_USERNAME`, `RDGCASH_ADMIN_PASSWORD` and `RDGCASH_ADMIN_EMAIL`. Each deploy creates or updates that administrator.
- **Turning off the public demo logins:** `admin` / `rdgcash-admin-2026` and `compliance` / `rdgcash-compliance-2026` are published in this repo. Set `RDGCASH_DEMO_STAFF=0` to stop creating them and to deactivate them if they already exist. Do this as soon as your own administrator works.

## Deploy on Vercel

Vercel detects `manage.py` and runs Django as a serverless function. Set **Root Directory** to `backend`.

### Connect a database (required for sign-ups to stick)

Vercel can run several copies of the app at once, and each one restarts from scratch. Without a database, each copy has its own temporary demo data: a customer who signs up on one copy is invisible to staff on another, and everything resets on every deploy.

1. In your Vercel project, open **Storage → Create Database → Neon (Postgres)**, then connect it to the project for all environments. This sets `DATABASE_URL`.
2. **Redeploy.**

That's all. In **demo mode** (the default), each deploy then:
- runs migrations and loads currencies, countries and billers
- adds the demo customers (`john`, `mei`, `amina`, `chidi`, `priya` / `rdgcash-demo-2026`), the demo staff logins and 30 days of activity. This happens only once; existing data is never reset.
- gives each new customer a one-time **USD 500 demo credit** when staff approve their KYC, so new accounts can send to each other
- keeps KYC documents **in the database**, so every staff member can open them

### Environment variables (Settings → Environment Variables)

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | **Required.** Use a long random value. |
| `RDGCASH_ADMIN_USERNAME`, `RDGCASH_ADMIN_PASSWORD`, `RDGCASH_ADMIN_EMAIL` | Your own administrator, created or updated on every deploy |
| `RDGCASH_DEMO_STAFF=0` | Turns off the public `admin` / `compliance` demo logins |
| `RDGCASH_MODE=production` | Before real customers: turns off all demo data, demo logins and demo credit |
| `KYC_S3_BUCKET`, `KYC_S3_ACCESS_KEY_ID`, `KYC_S3_SECRET_ACCESS_KEY`, plus `KYC_S3_REGION` (AWS) or `KYC_S3_ENDPOINT_URL` (Cloudflare R2) | Stores KYC documents in a private bucket. Recommended for production. |
| `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | Your custom domain, for example `rdgcash.com` and `https://rdgcash.com` |
| `FX_PROVIDER`, `FX_API_KEY` | The exchange-rate feed |
| `RDGCASH_DEMO_CREDIT_USD` | Changes the demo credit amount (`0` turns it off) |

Exchange rates refresh on demand (every `refresh_seconds`), so `run_fx_updater` isn't needed on Vercel.

## Live exchange rates

- **Feed:** rates come from a provider and refresh every `refresh_seconds` (default 60 s). `run_fx_updater` keeps them fresh in the background. As a safety net, any quote also triggers a refresh if the stored rates are older than that interval.
- **Live screens:** the dashboard total, the rates ticker and the send quote all re-price on their own as new rates arrive, with a "Live · updated Xs ago" status. Pages check for new rates every 3–10 seconds and slow down when the tab is hidden.
- **30-second rate lock:** the review screen locks the rate for 30 s, with a countdown. Confirming in time gets exactly that rate, using a signed token. If the lock has expired, the payment is re-quoted at the new live rate instead of going through.
- **Outages:** if the provider fails, the last good rates keep working until they are `max_stale_minutes` old (default 26 h). After that, payments that change currency are blocked.
- **Settings:** staff can change the provider, refresh interval, lock time, FX margin and pause, and trigger a manual refresh, under **Staff → Live FX**. Every change is audit-logged.

| `FX_PROVIDER` | Key (`FX_API_KEY`) | How often the provider updates |
|---|---|---|
| `open_er_api` (default) | none | daily (free) |
| `openexchangerates` | required | hourly; **every minute on paid plans** |
| `exchangerate_api` | required | up to every 5 minutes on paid plans |
| `simulated` | none | every refresh. Fake market moves for offline demos only; labelled "Simulated feed" |

For true real-time rates, use a paid plan and set `FX_REFRESH_SECONDS=30` or similar.

## Staff admin dashboard (`/staff/`)

- **Overview:** 30-day volume and fees (USD), customers and share verified, the KYC queue, cross-border share and customer float. Charts show daily volume and fees, a product mix, top corridors (for example America → Africa), the live FX status and the latest transactions.
- **KYC review:** a queue by status. Each applicant has their details, document previews (staff-only), a checklist, and Approve or Reject; rejecting requires a reason, which is shown to the customer. Approving moves straight to the next applicant.
- **Customers:** search and filter (verified, frozen, businesses, region). Each profile shows wallets, balance in USD and transactions. Staff can **freeze** an account: the customer can still sign in and receive money, but cannot move it out.
- **Transactions:** filter by type, period, minimum USD amount, cross-border or search, with totals and a **CSV export**.
- **Live FX:** rates with the customer rate after margin, 24-hour change, 7-day sparklines, the fetch log and feed settings.
- **Billers:** volume per biller, enable or disable, and add new billers (a settlement account is created automatically).
- **Audit log:** every staff action, with who, what and when.

Permissions use Django groups: the seeded **Compliance** group can review KYC and freeze accounts but cannot change FX settings.

## Features

- **Send**: to anyone by phone, email or username. They receive in their home
  currency. Two-step review screen with fee, rate and amount received, plus a live preview while typing.
- **Receive**: share your handle, request money (payer can pay from any of their wallets), add money by card, bank, M-Pesa, MTN MoMo, Alipay, UPI or ACH.
- **Pay**: utilities, airtime, TV, school fees, shops and suppliers (e.g.
  Guangzhou/Shenzhen/Yiwu traders), filtered by region, country and category. You enter the amount in the biller's currency.
- **Wallets**: hold several currencies, convert between them, withdraw.
- **History and receipts**, plus an admin for users, rates, billers and an immutable transaction view.

**Coverage:** 17 countries and 16 currencies.
- America: US, CA, MX, BR
- Asia: CN, IN, JP, SG, PH, AE
- Africa: NG, KE, GH, ZA, SN, CI, UG

To add more, edit `wallet/management/commands/seed_rdgcash.py` or use the admin.

## Accounts, KYC and public pages

- **Public site**: landing page (`/`), About (`/about/`), Terms, Privacy, AML & KYC and Cookie policies, with a footer linking them all.
- **Register / sign in**: sign-up requires accepting the Terms and Privacy Policy (stored as `accepted_terms_at`). Sign-in includes a password reset by email; in development the email prints to the console.
- **KYC**: after sign-up, customers land on **Verify identity**. They enter their legal name, date of birth, nationality, address, occupation and source of funds, then upload an ID (front and back) and a selfie. Business accounts also add a registration number and a certificate.
  - Uploads are checked for type (JPG, PNG or PDF), size (5 MB max), age 18+ and ID expiry.
  - Unverified users **can receive** money, but cannot send, pay, convert, add or withdraw until approved.
  - Staff review in **Admin → KYC profiles** using the *Approve* or *Reject* actions. The documents open through a staff-only link and are never public.
  - API: `POST /api/v1/auth/register/` and `GET/POST /api/v1/kyc/` (multipart).
- **Legal pages** are drafts. Have a lawyer review them for each market, set your company details with the environment variables `RDGCASH_LEGAL_NAME`, `RDGCASH_SUPPORT_EMAIL`, `RDGCASH_PRIVACY_EMAIL` and `RDGCASH_ADDRESS`, then set `RDGCASH_LEGAL_REVIEWED=1` to hide the draft notice.
- In production, plug in an automated ID and liveness provider (for example Smile ID, Onfido or Sumsub) and sanctions screening. Store documents in a private bucket.

## Fees (config/settings.py → `RDGCASH`)

| Route                               | Fee  |
|-------------------------------------|------|
| Same region, same currency          | 0%   |
| Same region, different currency     | 0.5% |
| Cross-border (different region)     | 1.5% |
| Limit per transaction               | USD 10,000 |

The fee is charged on top, so the recipient gets the full converted amount.

## How money moves

All balance changes go through `wallet/services.py`. Each operation:
1. runs in one DB transaction;
2. locks the wallets involved (`select_for_update`, in id order, to avoid deadlocks);
3. writes a `Transaction` and one `LedgerEntry` per wallet touched (with `balance_after`);
4. relies on a DB check constraint as a final guard: balances can't go negative.

Billers are merchant accounts, so a bill payment is a transfer into the biller's settlement wallet.

## REST API (`/api/v1/`)

Auth: `POST /api/v1/auth/token/` with `username` and `password` returns a token. Then send the header `Authorization: Token <key>`.

| Method | Endpoint | Body |
|---|---|---|
| GET  | `me/` | — |
| GET  | `wallets/`, `transactions/`, `transactions/<ref>/` | — |
| GET  | `currencies/`, `countries/` (public) | — |
| GET  | `billers/?region=ASIA&country=CN&category=SUPPLIER` | — |
| POST | `quote/` | `recipient, wallet, amount` |
| POST | `send/` | `recipient, wallet, amount, note?` |
| POST | `pay-bill/` | `biller, wallet, account, amount` (biller currency) |
| POST | `deposit/` | `wallet, amount, channel` |
| GET/POST | `requests/` | `payer, amount, note?` |
| POST | `requests/<id>/pay/` | `wallet` |
| POST | `requests/<id>/close/` | — (decline if payer, cancel if requester) |

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/token/ -d username=john -d password=rdgcash-demo-2026 | python -c "import sys,json;print(json.load(sys.stdin)['token'])")
curl -s -X POST localhost:8000/api/v1/send/ -H "Authorization: Token $TOKEN" \
     -H "Content-Type: application/json" -d '{"recipient":"+254712000001","wallet":1,"amount":"50"}'
```

## Before going live (required)

This is a working product foundation, not a licensed money transmitter. Before you handle real money:

- **Payment rails**: `services.deposit` and `services.withdraw` are integration points. Connect them to providers (e.g. Stripe or Flutterwave for cards, M-Pesa Daraja, MTN MoMo, Alipay, a banking partner). Credit wallets only from verified provider webhooks. The "Add money" form currently credits instantly for demo purposes, so disable or replace it.
- **FX rates**: the seeded rates are indicative placeholders. Add a scheduled job that updates `Currency.usd_rate` from a rates provider, and consider adding your spread.
- **Licensing and compliance**: money-transmitter or e-money licences in each market, KYC (identity verification at sign-up and tiered limits), AML transaction monitoring, and sanctions screening.
- **Security**:
  - PostgreSQL
  - `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=0` and `DJANGO_ALLOWED_HOSTS` set as environment variables
  - HTTPS with secure cookies
  - 2FA and a transaction PIN
  - rate limiting on login and the API
  - idempotency keys on API payments
  - audit logging
