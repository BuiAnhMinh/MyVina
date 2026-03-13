import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

PLACEHOLDER_PREFIXES = {
    "anh",
    "chi",
    "chị",
    "mr",
    "mrs",
    "ms",
    "ong",
    "ông",
    "ba",
    "bà",
    "co",
    "cô",
    "chu",
    "chú",
    "bac",
    "bác",
    "dr",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _strip_diacritics(text: str) -> str:
    normalized = unicodedata.normalize("NFD", text)
    without_marks = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    return without_marks.replace("đ", "d").replace("Đ", "d")


def _normalize_alias(value: str) -> str:
    lowered = " ".join(value.strip().lower().split())
    return _strip_diacritics(lowered)


def _dedupe_aliases(values: Iterable[str]) -> list[str]:
    deduped: dict[str, str] = {}
    for value in values:
        alias = " ".join(str(value).strip().split())
        if not alias:
            continue
        normalized = _normalize_alias(alias)
        if not normalized:
            continue
        deduped.setdefault(normalized, alias)
    return list(deduped.values())


def _slugify_user_key(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", _normalize_alias(value)).strip("_")
    return slug or "person"


def _placeholder_alias_variants(display_name: str) -> list[str]:
    aliases = [display_name]
    words = [word for word in display_name.split() if word]
    if len(words) > 1 and _normalize_alias(words[0]) in PLACEHOLDER_PREFIXES:
        aliases.append(" ".join(words[1:]))
    return _dedupe_aliases(aliases)


class SqliteDirectoryStore:
    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _init_db(self) -> None:
        with self._connect() as connection:
            self._migrate_user_aliases_if_needed(connection)
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_key TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    username TEXT,
                    telegram_id INTEGER UNIQUE,
                    email TEXT,
                    status TEXT NOT NULL,
                    team TEXT,
                    timezone TEXT,
                    created_at_iso TEXT NOT NULL,
                    updated_at_iso TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_aliases (
                    user_key TEXT NOT NULL,
                    alias_raw TEXT NOT NULL,
                    alias_normalized TEXT NOT NULL,
                    created_at_iso TEXT NOT NULL,
                    PRIMARY KEY (user_key, alias_normalized),
                    FOREIGN KEY (user_key) REFERENCES users(user_key) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_users_telegram_id ON users (telegram_id);
                CREATE INDEX IF NOT EXISTS idx_user_aliases_normalized ON user_aliases (alias_normalized);
                """
            )

    def _migrate_user_aliases_if_needed(self, connection: sqlite3.Connection) -> None:
        table_exists = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table' AND name = 'user_aliases'
            """
        ).fetchone()
        if table_exists is None:
            return

        alias_rows = connection.execute(
            """
            SELECT user_key, alias_raw, created_at_iso
            FROM user_aliases
            ORDER BY user_key, rowid
            """
        ).fetchall()
        existing_user_keys = {
            row["user_key"]
            for row in connection.execute("SELECT user_key FROM users").fetchall()
        }

        deduped_rows: list[tuple[str, str, str, str]] = []
        seen: set[tuple[str, str]] = set()
        for row in alias_rows:
            if row["user_key"] not in existing_user_keys:
                continue
            normalized = _normalize_alias(row["alias_raw"])
            if not normalized:
                continue
            key = (row["user_key"], normalized)
            if key in seen:
                continue
            seen.add(key)
            deduped_rows.append(
                (
                    row["user_key"],
                    row["alias_raw"],
                    normalized,
                    row["created_at_iso"],
                )
            )

        connection.execute("DROP INDEX IF EXISTS idx_user_aliases_normalized")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS user_aliases_new (
                user_key TEXT NOT NULL,
                alias_raw TEXT NOT NULL,
                alias_normalized TEXT NOT NULL,
                created_at_iso TEXT NOT NULL,
                PRIMARY KEY (user_key, alias_normalized),
                FOREIGN KEY (user_key) REFERENCES users(user_key) ON DELETE CASCADE
            )
            """
        )
        connection.execute("DELETE FROM user_aliases_new")
        for user_key, alias_raw, alias_normalized, created_at_iso in deduped_rows:
            connection.execute(
                """
                INSERT INTO user_aliases_new (
                    user_key,
                    alias_raw,
                    alias_normalized,
                    created_at_iso
                )
                VALUES (?, ?, ?, ?)
                """,
                (user_key, alias_raw, alias_normalized, created_at_iso),
            )

        connection.execute("DROP TABLE user_aliases")
        connection.execute("ALTER TABLE user_aliases_new RENAME TO user_aliases")

    def load_contacts(self) -> dict[str, dict]:
        with self._connect() as connection:
            user_rows = connection.execute(
                """
                SELECT user_key, display_name, username, telegram_id, email, status, team, timezone
                FROM users
                ORDER BY user_key
                """
            ).fetchall()
            alias_rows = connection.execute(
                """
                SELECT user_key, alias_raw
                FROM user_aliases
                ORDER BY user_key, alias_raw
                """
            ).fetchall()

        contacts: dict[str, dict] = {}
        for row in user_rows:
            contacts[row["user_key"]] = {
                "display_name": row["display_name"],
                "username": row["username"] or "",
                "telegram_id": row["telegram_id"],
                "email": row["email"] or "",
                "status": row["status"],
                "team": row["team"] or "",
                "timezone": row["timezone"] or "",
                "aliases": [],
            }

        for row in alias_rows:
            contact = contacts.get(row["user_key"])
            if contact is not None:
                contact["aliases"].append(row["alias_raw"])

        return contacts

    def find_by_telegram_id(self, telegram_id: int) -> Optional[dict]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT user_key, display_name, username, telegram_id, email, status, team, timezone
                FROM users
                WHERE telegram_id = ?
                """,
                (telegram_id,),
            ).fetchone()
            if row is None:
                return None

            alias_rows = connection.execute(
                """
                SELECT alias_raw
                FROM user_aliases
                WHERE user_key = ?
                ORDER BY alias_raw
                """,
                (row["user_key"],),
            ).fetchall()

        return {
            "key": row["user_key"],
            "display_name": row["display_name"],
            "username": row["username"] or "",
            "telegram_id": row["telegram_id"],
            "email": row["email"] or "",
            "status": row["status"],
            "team": row["team"] or "",
            "timezone": row["timezone"] or "",
            "aliases": [alias_row["alias_raw"] for alias_row in alias_rows],
        }

    def find_by_alias(self, alias: str) -> Optional[dict]:
        normalized_alias = _normalize_alias(alias)
        if not normalized_alias:
            return None

        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT user_key
                FROM user_aliases
                WHERE alias_normalized = ?
                ORDER BY user_key
                """,
                (normalized_alias,),
            ).fetchall()

        if len(rows) != 1:
            return None
        return self.get_by_key(rows[0]["user_key"])

    def get_by_key(self, user_key: str) -> Optional[dict]:
        normalized_key = str(user_key).strip()
        if not normalized_key:
            return None

        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT user_key, display_name, username, telegram_id, email, status, team, timezone
                FROM users
                WHERE user_key = ?
                """,
                (normalized_key,),
            ).fetchone()
            if row is None:
                return None

            alias_rows = connection.execute(
                """
                SELECT alias_raw
                FROM user_aliases
                WHERE user_key = ?
                ORDER BY alias_raw
                """,
                (normalized_key,),
            ).fetchall()

        return {
            "key": row["user_key"],
            "display_name": row["display_name"],
            "username": row["username"] or "",
            "telegram_id": row["telegram_id"],
            "email": row["email"] or "",
            "status": row["status"],
            "team": row["team"] or "",
            "timezone": row["timezone"] or "",
            "aliases": [alias_row["alias_raw"] for alias_row in alias_rows],
        }

    def upsert_user(
        self,
        user_key: str,
        display_name: str,
        *,
        aliases: Iterable[str] = (),
        username: str = "",
        telegram_id: Optional[int] = None,
        email: str = "",
        status: str = "connected",
        team: str = "",
        timezone: str = "",
    ) -> None:
        now_iso = _utc_now_iso()
        normalized_key = str(user_key).strip()
        if not normalized_key:
            raise ValueError("user_key must not be empty")

        cleaned_display_name = " ".join(display_name.strip().split())
        if not cleaned_display_name:
            raise ValueError("display_name must not be empty")

        cleaned_aliases = _dedupe_aliases(
            [normalized_key, cleaned_display_name, *aliases]
        )

        with self._connect() as connection:
            existing = connection.execute(
                "SELECT created_at_iso FROM users WHERE user_key = ?",
                (normalized_key,),
            ).fetchone()
            created_at_iso = existing["created_at_iso"] if existing else now_iso

            connection.execute(
                """
                INSERT INTO users (
                    user_key,
                    display_name,
                    username,
                    telegram_id,
                    email,
                    status,
                    team,
                    timezone,
                    created_at_iso,
                    updated_at_iso
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_key) DO UPDATE SET
                    display_name = excluded.display_name,
                    username = excluded.username,
                    telegram_id = excluded.telegram_id,
                    email = excluded.email,
                    status = excluded.status,
                    team = excluded.team,
                    timezone = excluded.timezone,
                    updated_at_iso = excluded.updated_at_iso
                """,
                (
                    normalized_key,
                    cleaned_display_name,
                    username.strip(),
                    telegram_id,
                    email.strip(),
                    status.strip() or "connected",
                    team.strip(),
                    timezone.strip(),
                    created_at_iso,
                    now_iso,
                ),
            )

            connection.execute(
                "DELETE FROM user_aliases WHERE user_key = ?",
                (normalized_key,),
            )
            for alias in cleaned_aliases:
                connection.execute(
                    """
                    INSERT INTO user_aliases (
                        user_key,
                        alias_raw,
                        alias_normalized,
                        created_at_iso
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        normalized_key,
                        alias,
                        _normalize_alias(alias),
                        now_iso,
                    ),
                )

    def import_legacy_json(self, path: str) -> int:
        payload = json.loads(Path(path).read_text())
        if not isinstance(payload, dict):
            raise ValueError("Legacy users file must contain a JSON object.")

        imported = 0
        for user_key, raw_user in payload.items():
            if not isinstance(raw_user, dict):
                continue

            aliases = raw_user.get("aliases", [])
            status = "connected" if raw_user.get("telegram_id") is not None else "unknown"
            self.upsert_user(
                str(user_key),
                str(raw_user.get("display_name", user_key)).strip() or str(user_key),
                aliases=[alias for alias in aliases if isinstance(alias, str)],
                username=str(raw_user.get("username", "")).strip(),
                telegram_id=_to_optional_int(raw_user.get("telegram_id")),
                email=str(raw_user.get("email", "")).strip(),
                status=status,
                team=str(raw_user.get("team", "")).strip(),
                timezone=str(raw_user.get("timezone", "")).strip(),
            )
            imported += 1

        return imported

    def connect_telegram_user(
        self,
        user_key: str,
        *,
        telegram_id: int,
        display_name: str,
        username: str = "",
    ) -> dict:
        existing = self.get_by_key(user_key)
        merged_aliases: list[str] = []
        if existing:
            merged_aliases.extend(existing.get("aliases", []))
        if display_name:
            merged_aliases.append(display_name)
        if username:
            merged_aliases.append(username)

        self.upsert_user(
            user_key,
            (existing or {}).get("display_name") or display_name or user_key,
            aliases=merged_aliases,
            username=username or str((existing or {}).get("username", "")).strip(),
            telegram_id=telegram_id,
            email=str((existing or {}).get("email", "")).strip(),
            status="connected",
            team=str((existing or {}).get("team", "")).strip(),
            timezone=str((existing or {}).get("timezone", "")).strip(),
        )
        connected = self.get_by_key(user_key)
        if connected is None:
            raise RuntimeError(f"Failed to connect user {user_key}")
        return connected

    def ensure_telegram_user(
        self,
        *,
        telegram_id: int,
        display_name: str,
        username: str = "",
    ) -> dict:
        existing = self.find_by_telegram_id(telegram_id)
        if existing:
            return self.connect_telegram_user(
                existing["key"],
                telegram_id=telegram_id,
                display_name=display_name,
                username=username,
            )

        user_key = f"tg_{telegram_id}"
        self.upsert_user(
            user_key,
            display_name or user_key,
            aliases=[display_name, username],
            username=username,
            telegram_id=telegram_id,
            status="connected",
        )
        connected = self.find_by_telegram_id(telegram_id)
        if connected is None:
            raise RuntimeError(f"Failed to create Telegram user {telegram_id}")
        return connected

    def create_placeholder_user(
        self,
        display_name: str,
        *,
        aliases: Iterable[str] = (),
    ) -> dict:
        cleaned_display_name = " ".join(str(display_name).strip().split())
        if not cleaned_display_name:
            raise ValueError("display_name must not be empty")

        candidate_aliases = _dedupe_aliases(
            [cleaned_display_name, *_placeholder_alias_variants(cleaned_display_name), *aliases]
        )
        for alias in candidate_aliases:
            existing = self.find_by_alias(alias)
            if existing is not None:
                return existing

        base_key = f"person_{_slugify_user_key(cleaned_display_name)}"
        user_key = base_key
        suffix = 2
        while self.get_by_key(user_key) is not None:
            user_key = f"{base_key}_{suffix}"
            suffix += 1

        self.upsert_user(
            user_key,
            cleaned_display_name,
            aliases=candidate_aliases,
            status="unknown",
        )
        created = self.get_by_key(user_key)
        if created is None:
            raise RuntimeError(f"Failed to create placeholder user {cleaned_display_name}")
        return created

    def update_email(self, user_key: str, email: str) -> dict:
        existing = self.get_by_key(user_key)
        if existing is None:
            raise KeyError(f"Unknown user_key: {user_key}")

        self.upsert_user(
            user_key,
            existing["display_name"],
            aliases=existing.get("aliases", []),
            username=str(existing.get("username", "")).strip(),
            telegram_id=existing.get("telegram_id"),
            email=email,
            status=str(existing.get("status", "connected")).strip() or "connected",
            team=str(existing.get("team", "")).strip(),
            timezone=str(existing.get("timezone", "")).strip(),
        )
        updated = self.get_by_key(user_key)
        if updated is None:
            raise RuntimeError(f"Failed to update email for user {user_key}")
        return updated


def _to_optional_int(value: object) -> Optional[int]:
    if value is None or value == "":
        return None
    return int(value)
