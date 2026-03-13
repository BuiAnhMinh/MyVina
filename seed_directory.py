import argparse
from pathlib import Path

from config import load_settings
from directory import SqliteDirectoryStore


def main() -> None:
    settings = load_settings()

    parser = argparse.ArgumentParser(
        description="Import a legacy demo_users.json file into the SQLite user directory."
    )
    parser.add_argument(
        "source",
        nargs="?",
        default="demo_users.json",
        help="Path to the legacy JSON file to import.",
    )
    args = parser.parse_args()

    source_path = Path(args.source).expanduser().resolve()
    store = SqliteDirectoryStore(settings.database_path)
    imported = store.import_legacy_json(str(source_path))
    print(
        f"Imported {imported} users from {source_path} into {settings.database_path}."
    )


if __name__ == "__main__":
    main()
