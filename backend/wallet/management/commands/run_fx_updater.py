"""Long-running worker that keeps rates live.

    python manage.py run_fx_updater            # uses FXConfig.refresh_seconds
    python manage.py run_fx_updater --interval 30

Run it under systemd / supervisor / a container next to the web app.
"""
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from wallet import fx
from wallet.models import FXConfig


class Command(BaseCommand):
    help = "Continuously refresh live FX rates."

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=int, default=0, help="Seconds between refreshes (default: FXConfig)")

    def handle(self, *args, interval=0, **opts):
        self.stdout.write("Live FX updater started. Ctrl+C to stop.")
        while True:
            close_old_connections()
            cfg = FXConfig.get()
            f = fx.refresh_rates()
            if f is None:
                self.stdout.write("paused")
            elif f.ok:
                self.stdout.write(f"{f.fetched_at:%H:%M:%S} {f.provider}: {f.currencies_updated} changed")
            else:
                self.stderr.write(f"{f.fetched_at:%H:%M:%S} {f.provider} failed: {f.error}")
            time.sleep(interval or cfg.refresh_seconds)
