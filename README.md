# RDGCASH — Send · Receive · Pay across America, Asia and Africa

| Folder | What it is |
|---|---|
| `/` (`index.html`) | Interactive demo website for **GitHub Pages**. It runs entirely in the browser with demo data and a **simulated** exchange-rate feed. Nothing is saved; it resets on reload. |
| [`backend/`](backend/) | The real **Django** app: wallets, live FX, KYC, admin dashboard (`/staff/`) and REST API. Deploy it on **Vercel** with Root Directory `backend` (see [deployment guide](backend/README.md#deploy-on-vercel)), or on Render, Railway, Fly.io or a VPS. |

## Demo logins (demo data only)

- **Customers:** `john`, `mei`, `amina`, `chidi`, `priya`. Password `rdgcash-demo-2026`.
- **Admin dashboard:** `admin` / `rdgcash-admin-2026` (full access) or `compliance` / `rdgcash-compliance-2026` (KYC and customers only).

Delete these accounts or change their passwords before using the backend with real customers.

## Run the backend locally

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_rdgcash --demo --history
python manage.py runserver            # http://127.0.0.1:8000 · staff at /staff/
```
