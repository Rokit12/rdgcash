"""Vercel build step (runs after dependencies are installed).

* With DATABASE_URL (Postgres): apply migrations and load reference data
  (currencies, countries, billers). In demo mode (the default) it also adds the
  demo customers, staff logins and 30 days of activity once; existing data is
  never reset. RDGCASH_MODE=production (or RDGCASH_DEMO_DATA=0) skips the demo data.
* Without DATABASE_URL: build a demo SQLite database (plus sample KYC files)
  in demo_db/. It ships with the function and is copied to /tmp at startup.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def manage(*args, env=None):
    print("$ manage.py", " ".join(args), flush=True)
    subprocess.run([sys.executable, str(HERE / "manage.py"), *args], check=True, env=env or os.environ.copy())


def main():
    if os.environ.get("DATABASE_URL"):
        manage("migrate", "--noinput")
        args = ["seed_rdgcash"]
        demo_mode = os.environ.get("RDGCASH_MODE", "demo") != "production"
        if os.environ.get("RDGCASH_DEMO_DATA", "1" if demo_mode else "0") == "1":
            args += ["--demo", "--history"]
        manage(*args)
        return

    demo = HERE / "demo_db"
    shutil.rmtree(demo, ignore_errors=True)
    demo.mkdir()
    env = {**os.environ, "RDGCASH_BUILDING": "1"}
    manage("migrate", "--noinput", env=env)
    manage("seed_rdgcash", "--demo", "--history", env=env)
    print("Demo database ready:", demo / "demo.sqlite3", flush=True)


if __name__ == "__main__":
    main()
