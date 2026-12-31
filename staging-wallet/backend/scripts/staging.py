"""Fail-closed staging entry points; never enable live payments here."""
import os
import sys
import time

from app.core.config import settings
from scripts.deploy_database import main as migrate


def main():
    if settings.APP_ENV != "staging" or settings.AUTO_CREATE_SCHEMA:
        raise ValueError("Use explicit staging configuration and deployment migrations")
    settings.validate_payments()
    if len(sys.argv) != 2 or sys.argv[1] not in ("web", "worker"):
        raise ValueError("Choose staging web or worker")
    # Both processes can start concurrently. Advisory locking serializes migration
    # work; readiness never depends on the worker winning a first-deploy race.
    for attempt in range(12):
        try:
            migrate()
            break
        except Exception:
            if attempt == 11: raise RuntimeError("Staging database initialization failed") from None
            time.sleep(5)
    if sys.argv[1] == "worker":
        os.execvp(sys.executable, [sys.executable, "-m", "scripts.payment_worker"])
    os.execvp(sys.executable, [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0",
                             "--port", os.environ.get("PORT", "10000"), "--proxy-headers", "--forwarded-allow-ips", "*"])


if __name__ == "__main__":
    main()
