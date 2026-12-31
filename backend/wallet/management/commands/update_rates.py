from django.core.management.base import BaseCommand

from wallet import fx


class Command(BaseCommand):
    help = "Fetch live FX rates once from the configured provider (use in cron)."

    def handle(self, *args, **opts):
        f = fx.refresh_rates(force=True)
        if f and f.ok:
            self.stdout.write(self.style.SUCCESS(f"✓ {f.provider}: {f.currencies_updated} currencies changed"))
        else:
            self.stderr.write(f"✗ refresh failed: {f.error if f else 'paused'}")
