#!/usr/bin/env python3

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import load_settings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate local or server configuration before running the MyVina bot."
    )
    parser.add_argument(
        "--strict-calendar",
        action="store_true",
        help="Treat missing Google Calendar files as errors instead of warnings.",
    )
    args = parser.parse_args()

    settings = load_settings()
    env_path = ROOT / ".env"

    errors: list[str] = []
    warnings: list[str] = []

    if sys.version_info < (3, 10):
        errors.append(
            f"Python {sys.version_info.major}.{sys.version_info.minor} detected. "
            "Use Python 3.10 or newer."
        )

    if not env_path.exists():
        errors.append(f"Missing {env_path}. Copy .env.example to .env first.")

    if not settings.telegram_bot_token:
        errors.append("Missing TELEGRAM_BOT_TOKEN.")

    if not (settings.elevenlabs_api_key or settings.openrouter_api_key):
        warnings.append(
            "Voice transcription is disabled because neither ELEVENLABS_API_KEY nor "
            "OPENROUTER_API_KEY is set."
        )

    database_path = Path(settings.database_path)
    if database_path.name == "myvina.sqlite3" and database_path.parent == ROOT:
        warnings.append(
            "DATABASE_PATH still points to the repo-local SQLite file. "
            "Prefer a server-specific path for production."
        )

    credentials_path = Path(settings.google_credentials_path)
    token_path = Path(settings.google_token_path)
    calendar_message = (
        "Google Calendar files are incomplete. "
        "Run scripts/bootstrap_google_token.py locally and upload credentials.json + token.json."
    )
    if not credentials_path.exists():
        target = errors if args.strict_calendar else warnings
        target.append(
            f"{calendar_message} Missing credentials file at {credentials_path}."
        )
    if not token_path.exists():
        target = errors if args.strict_calendar else warnings
        target.append(f"{calendar_message} Missing token file at {token_path}.")

    print(f"Repo: {ROOT}")
    print(f"Python: {sys.version.split()[0]}")
    print(f"Database path: {database_path}")
    print(f"Google credentials path: {credentials_path}")
    print(f"Google token path: {token_path}")

    if warnings:
        print("\nWarnings:")
        for warning in warnings:
            print(f"- {warning}")

    if errors:
        print("\nErrors:")
        for error in errors:
            print(f"- {error}")
        return 1

    print("\nPreflight check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
