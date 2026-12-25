"""Seed clearly marked DEMO disaster alerts for Pakistan regions.

Use this to verify in-app notifications and SMTP alert emails end-to-end
without waiting for live disasters. Every active user in the database receives
one email per alert through the normal ``create_alert`` pipeline.

Usage (from the backend directory):
    python seed_demo_alerts.py          # skip alerts already raised in the last 24h
    python seed_demo_alerts.py --force  # create and email all three again
"""

import os
import sys
import time

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), '..', '.env'))

from database.db_app_data import (  # noqa: E402
    _recent_alert_exists,
    create_alert,
)
from services.email_service import smtp_configured  # noqa: E402

DEMO_ALERTS = [
    {
        "type": "flood",
        "severity": "extreme",
        "location": "Sukkur, Sindh",
        "message": (
            "[DEMO] Extreme flood warning for Sukkur, Sindh: Indus water level rising "
            "rapidly. Residents in low-lying areas should evacuate to higher ground."
        ),
    },
    {
        "type": "earthquake",
        "severity": "high",
        "location": "Quetta, Balochistan",
        "message": (
            "[DEMO] M6.2 earthquake detected near Quetta, Balochistan. "
            "Expect aftershocks; check buildings before re-entering."
        ),
    },
    {
        "type": "wildfire",
        "severity": "high",
        "location": "Murree, Punjab",
        "message": (
            "[DEMO] Active forest wildfire reported near Murree, Punjab. "
            "Avoid the affected hills and follow local evacuation guidance."
        ),
    },
]


def main() -> None:
    force = "--force" in sys.argv
    print(f"SMTP configured: {smtp_configured()}")
    created = 0
    for item in DEMO_ALERTS:
        if not force and _recent_alert_exists(
            item["type"], item["location"], item["message"]
        ):
            print(f"SKIP (recent duplicate): {item['type']} - {item['location']}")
            continue
        ok = create_alert(
            item["type"],
            item["message"],
            item["severity"],
            item["location"],
            notify=True,
        )
        print(f"{'CREATED' if ok else 'FAILED'}: {item['type']} - {item['location']}")
        created += int(ok)
    if created:
        # create_alert sends emails on background threads.
        time.sleep(3)
        print(f"Done. {created} demo alert(s) queued for in-app + email delivery.")


if __name__ == "__main__":
    main()
