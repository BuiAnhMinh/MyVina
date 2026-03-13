#!/usr/bin/env python3

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from calendar_service import CalendarService
from config import load_settings


def main() -> int:
    settings = load_settings()
    credentials_path = Path(settings.google_credentials_path)

    if not credentials_path.exists():
        raise RuntimeError(
            f"Missing Google client credentials at {credentials_path}. "
            "Place credentials.json first, then rerun this script."
        )

    service = CalendarService(settings)
    token_path = service.ensure_credentials()
    print(f"Saved Google Calendar OAuth token to {token_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
