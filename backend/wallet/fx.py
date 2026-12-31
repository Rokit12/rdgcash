"""Live foreign-exchange rates.

How "real time" works in RDGCASH:

1. Rates are pulled from a provider every `FXConfig.refresh_seconds`
   (default 60 s). In production run `python manage.py run_fx_updater`
   (or a cron / Celery beat job). As a safety net, any quote or rates API
   call also triggers a refresh when the stored rates are older than the
   refresh interval, so rates never silently go stale.
2. Browsers poll `/api/v1/rates/` every few seconds, so balances, tickers
   and quotes re-price on screen as soon as new rates land.
3. When a customer reviews a payment, the rate is locked for
   `quote_lock_seconds` (default 30 s) with a signed token. Confirming
   within the window uses exactly that rate; after it, the payment is
   re-quoted at the new live rate before anything moves.
4. If the provider fails, the last good rates keep working until they are
   older than `max_stale_minutes`; after that FX payments are blocked.

How fresh the numbers are depends on the provider plan: the free
open.er-api.com feed updates once a day; paid feeds update every minute.
"""
import json
import logging
import random
import urllib.request
from datetime import datetime, timedelta, timezone as dt_tz
from decimal import Decimal

from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.db import transaction as db_transaction
from django.utils import timezone

from .models import Currency, FXConfig, RateFetch, RateHistory

log = logging.getLogger("rdgcash.fx")
LOCK_SALT = "rdgcash.fx.quote-lock"


class FXUnavailable(Exception):
    pass


# ------------------------------------------------------------------ providers


def _http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "RDGCASH/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=settings.RDGCASH_FX["TIMEOUT_SECONDS"]) as r:  # noqa: S310 (fixed https URLs)
        return json.loads(r.read().decode())


def _ts(epoch):
    return datetime.fromtimestamp(int(epoch), tz=dt_tz.utc) if epoch else None


def fetch_open_er_api(key):
    d = _http_json("https://open.er-api.com/v6/latest/USD")
    if d.get("result") != "success":
        raise FXUnavailable(d.get("error-type", "provider error"))
    return d["rates"], _ts(d.get("time_last_update_unix"))


def fetch_openexchangerates(key):
    if not key:
        raise FXUnavailable("FX_API_KEY is not set for Open Exchange Rates")
    d = _http_json(f"https://openexchangerates.org/api/latest.json?app_id={key}&base=USD")
    if "rates" not in d:
        raise FXUnavailable(d.get("description", "provider error"))
    return d["rates"], _ts(d.get("timestamp"))


def fetch_exchangerate_api(key):
    if not key:
        raise FXUnavailable("FX_API_KEY is not set for ExchangeRate-API")
    d = _http_json(f"https://v6.exchangerate-api.com/v6/{key}/latest/USD")
    if d.get("result") != "success":
        raise FXUnavailable(d.get("error-type", "provider error"))
    return d["conversion_rates"], _ts(d.get("time_last_update_unix"))


def fetch_simulated(key):
    """Random walk around the current rates (±0.15% per tick). Development only."""
    rates = {}
    for c in Currency.objects.exclude(code="USD"):
        drift = Decimal(str(random.uniform(-0.0015, 0.0015)))
        rates[c.code] = c.usd_rate * (1 + drift)
    rates["USD"] = Decimal(1)
    return rates, timezone.now()


PROVIDERS = {
    "open_er_api": fetch_open_er_api,
    "openexchangerates": fetch_openexchangerates,
    "exchangerate_api": fetch_exchangerate_api,
    "simulated": fetch_simulated,
}


# ------------------------------------------------------------------- refresh


def last_success():
    return RateFetch.objects.filter(ok=True).first()


def refresh_rates(force=False):
    """Pull rates from the configured provider. Returns the RateFetch row."""
    cfg = FXConfig.get()
    if cfg.paused and not force:
        return None
    try:
        raw, provider_ts = PROVIDERS[cfg.provider](settings.RDGCASH_FX["API_KEY"])
    except Exception as e:  # network, parsing, auth… keep the last good rates
        log.warning("FX refresh failed (%s): %s", cfg.provider, e)
        return RateFetch.objects.create(provider=cfg.provider, ok=False, error=str(e)[:300])

    now = timezone.now()
    updated = 0
    with db_transaction.atomic():
        for cur in Currency.objects.select_for_update():
            if cur.code == "USD" or cur.code not in raw:
                continue
            new = Decimal(str(raw[cur.code])).quantize(Decimal("0.00000001"))
            if new <= 0:
                continue
            if new != cur.usd_rate:
                RateHistory.objects.create(currency=cur, usd_rate=new, at=now)
                updated += 1
            cur.usd_rate, cur.rate_updated_at = new, now
            cur.save(update_fields=["usd_rate", "rate_updated_at", "updated_at"])
        fetch = RateFetch.objects.create(provider=cfg.provider, ok=True, currencies_updated=updated,
                                         provider_timestamp=provider_ts)
    RateHistory.objects.filter(at__lt=now - timedelta(days=35)).delete()
    RateFetch.objects.filter(fetched_at__lt=now - timedelta(days=7)).delete()
    cache.set("fx:version", now.timestamp(), None)
    return fetch


def ensure_fresh():
    """Refresh if the stored rates are older than the refresh interval.

    A short cache lock stops many simultaneous requests from all calling
    the provider at once.
    """
    cfg = FXConfig.get()
    if cfg.paused:
        return
    last = last_success()
    if last and (timezone.now() - last.fetched_at).total_seconds() < cfg.refresh_seconds:
        return
    if cache.add("fx:refresh-lock", 1, timeout=20):
        try:
            refresh_rates()
        finally:
            cache.delete("fx:refresh-lock")


def status():
    cfg = FXConfig.get()
    last = last_success()
    last_any = RateFetch.objects.first()
    age = (timezone.now() - last.fetched_at).total_seconds() if last else None
    return {
        "provider": cfg.provider,
        "provider_label": cfg.get_provider_display(),
        "simulated": cfg.provider == "simulated",
        "paused": cfg.paused,
        "refresh_seconds": cfg.refresh_seconds,
        "quote_lock_seconds": cfg.quote_lock_seconds,
        "markup_percent": cfg.markup_percent,
        "last_success": last.fetched_at if last else None,
        "provider_timestamp": last.provider_timestamp if last else None,
        "age_seconds": int(age) if age is not None else None,
        "stale": age is None or age > cfg.max_stale_minutes * 60,
        "last_error": last_any.error if last_any and not last_any.ok else "",
    }


def require_usable_rates():
    if status()["stale"] and not FXConfig.get().paused:
        raise FXUnavailable("Exchange rates are temporarily unavailable. Please try again in a few minutes.")


def change_24h(currency):
    past = RateHistory.objects.filter(currency=currency, at__lte=timezone.now() - timedelta(hours=24)).first()
    if not past or not past.usd_rate:
        return None
    # Positive = the currency strengthened against USD.
    return ((past.usd_rate / currency.usd_rate) - 1) * 100


# ------------------------------------------------------------- quote locks


def make_lock(src_code, dst_code, amount, rate, seconds):
    return signing.dumps({"s": src_code, "d": dst_code, "a": str(amount), "r": str(rate),
                          "x": (timezone.now() + timedelta(seconds=seconds)).timestamp()}, salt=LOCK_SALT)


def read_lock(token, src_code, dst_code, amount):
    """Return the locked rate if the token is valid and unexpired, else None."""
    if not token:
        return None
    try:
        d = signing.loads(token, salt=LOCK_SALT, max_age=3600)
    except signing.BadSignature:
        return None
    if d["s"] != src_code or d["d"] != dst_code or Decimal(d["a"]) != Decimal(amount):
        return None
    if timezone.now().timestamp() > d["x"]:
        return None
    return Decimal(d["r"])
