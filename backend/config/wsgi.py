"""WSGI entrypoint (also what Vercel runs)."""
import os
import shutil
from pathlib import Path

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_wsgi_application()


def _prepare_vercel_demo_db():
    """On Vercel without DATABASE_URL, start each instance from the demo database built at deploy time."""
    from django.conf import settings

    db = Path(settings.DATABASES["default"]["NAME"])
    if db.exists():
        return
    template = Path(settings.DEMO_DB_TEMPLATE)
    if template.exists():
        shutil.copyfile(template, db)
        media = template.parent / "media"
        if media.exists():
            shutil.copytree(media, settings.MEDIA_ROOT, dirs_exist_ok=True)
    else:  # build step didn't run: create it now (slower first request)
        from django.core.management import call_command
        call_command("migrate", interactive=False, verbosity=0)
        call_command("seed_rdgcash", demo=True, history=True, verbosity=0)


if os.environ.get("VERCEL") and not os.environ.get("DATABASE_URL"):
    _prepare_vercel_demo_db()
