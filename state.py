import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Optional


class MeetingState(str, Enum):
    AWAITING_REQUESTER_CONFIRMATION = "AWAITING_REQUESTER_CONFIRMATION"
    AWAITING_TARGET_CONNECT = "AWAITING_TARGET_CONNECT"
    AWAITING_TARGET_EMAIL = "AWAITING_TARGET_EMAIL"
    AWAITING_TARGET_REPLY = "AWAITING_TARGET_REPLY"
    AWAITING_FINAL_CONFIRMATION = "AWAITING_FINAL_CONFIRMATION"
    AWAITING_REQUESTER_EMAIL = "AWAITING_REQUESTER_EMAIL"
    SCHEDULED = "SCHEDULED"
    CANCELLED = "CANCELLED"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class MeetingRequest:
    id: str
    requester_key: str
    requester_id: int
    requester_name: str
    target_key: str
    target_id: Optional[int]
    target_name: str
    requested_time_iso: str
    proposed_time_iso: str
    state: str
    created_at_iso: str

    @classmethod
    def create(
        cls,
        requester_key: str,
        requester_id: int,
        requester_name: str,
        target_key: str,
        target_id: Optional[int],
        target_name: str,
        requested_time_iso: str,
    ) -> "MeetingRequest":
        return cls(
            id=str(uuid.uuid4()),
            requester_key=requester_key,
            requester_id=requester_id,
            requester_name=requester_name,
            target_key=target_key,
            target_id=target_id,
            target_name=target_name,
            requested_time_iso=requested_time_iso,
            proposed_time_iso=requested_time_iso,
            state=MeetingState.AWAITING_REQUESTER_CONFIRMATION.value,
            created_at_iso=_utc_now_iso(),
        )


@dataclass
class PendingInvite:
    id: str
    meeting_request_id: str
    target_key: str
    invite_token: str
    status: str
    claimed_by_telegram_id: Optional[int]
    created_at_iso: str
    expires_at_iso: str

    @classmethod
    def create(
        cls,
        *,
        meeting_request_id: str,
        target_key: str,
        invite_token: str,
        expires_in_days: int = 7,
    ) -> "PendingInvite":
        now = datetime.now(timezone.utc).replace(microsecond=0)
        return cls(
            id=str(uuid.uuid4()),
            meeting_request_id=meeting_request_id,
            target_key=target_key,
            invite_token=invite_token,
            status="pending",
            claimed_by_telegram_id=None,
            created_at_iso=now.isoformat(),
            expires_at_iso=(now + timedelta(days=expires_in_days)).isoformat(),
        )


class SqliteStateStore:
    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def _init_db(self) -> None:
        with self._connect() as connection:
            self._migrate_meeting_requests_if_needed(connection)
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS meeting_requests (
                    id TEXT PRIMARY KEY,
                    requester_key TEXT NOT NULL,
                    requester_id INTEGER NOT NULL,
                    requester_name TEXT NOT NULL,
                    target_key TEXT NOT NULL,
                    target_id INTEGER,
                    target_name TEXT NOT NULL,
                    requested_time_iso TEXT NOT NULL,
                    proposed_time_iso TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at_iso TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_meeting_requests_requester
                ON meeting_requests (requester_id, created_at_iso)
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_meeting_requests_target
                ON meeting_requests (target_id, created_at_iso)
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_invites (
                    id TEXT PRIMARY KEY,
                    meeting_request_id TEXT NOT NULL UNIQUE,
                    target_key TEXT NOT NULL,
                    invite_token TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    claimed_by_telegram_id INTEGER,
                    created_at_iso TEXT NOT NULL,
                    expires_at_iso TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_pending_invites_token
                ON pending_invites (invite_token)
                """
            )

    def _migrate_meeting_requests_if_needed(self, connection: sqlite3.Connection) -> None:
        table_exists = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table' AND name = 'meeting_requests'
            """
        ).fetchone()
        if table_exists is None:
            return

        columns = {
            row["name"]: row
            for row in connection.execute("PRAGMA table_info(meeting_requests)").fetchall()
        }
        target_id_column = columns.get("target_id")
        if target_id_column is None or int(target_id_column["notnull"]) == 0:
            return

        connection.execute("DROP INDEX IF EXISTS idx_meeting_requests_requester")
        connection.execute("DROP INDEX IF EXISTS idx_meeting_requests_target")
        connection.execute(
            """
            CREATE TABLE meeting_requests_new (
                id TEXT PRIMARY KEY,
                requester_key TEXT NOT NULL,
                requester_id INTEGER NOT NULL,
                requester_name TEXT NOT NULL,
                target_key TEXT NOT NULL,
                target_id INTEGER,
                target_name TEXT NOT NULL,
                requested_time_iso TEXT NOT NULL,
                proposed_time_iso TEXT NOT NULL,
                state TEXT NOT NULL,
                created_at_iso TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO meeting_requests_new (
                id,
                requester_key,
                requester_id,
                requester_name,
                target_key,
                target_id,
                target_name,
                requested_time_iso,
                proposed_time_iso,
                state,
                created_at_iso
            )
            SELECT
                id,
                requester_key,
                requester_id,
                requester_name,
                target_key,
                target_id,
                target_name,
                requested_time_iso,
                proposed_time_iso,
                state,
                created_at_iso
            FROM meeting_requests
            """
        )
        connection.execute("DROP TABLE meeting_requests")
        connection.execute("ALTER TABLE meeting_requests_new RENAME TO meeting_requests")

    def upsert(self, request: MeetingRequest) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO meeting_requests (
                    id,
                    requester_key,
                    requester_id,
                    requester_name,
                    target_key,
                    target_id,
                    target_name,
                    requested_time_iso,
                    proposed_time_iso,
                    state,
                    created_at_iso
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    requester_key = excluded.requester_key,
                    requester_id = excluded.requester_id,
                    requester_name = excluded.requester_name,
                    target_key = excluded.target_key,
                    target_id = excluded.target_id,
                    target_name = excluded.target_name,
                    requested_time_iso = excluded.requested_time_iso,
                    proposed_time_iso = excluded.proposed_time_iso,
                    state = excluded.state,
                    created_at_iso = excluded.created_at_iso
                """,
                (
                    request.id,
                    request.requester_key,
                    request.requester_id,
                    request.requester_name,
                    request.target_key,
                    request.target_id,
                    request.target_name,
                    request.requested_time_iso,
                    request.proposed_time_iso,
                    request.state,
                    request.created_at_iso,
                ),
            )

    def upsert_pending_invite(self, invite: PendingInvite) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO pending_invites (
                    id,
                    meeting_request_id,
                    target_key,
                    invite_token,
                    status,
                    claimed_by_telegram_id,
                    created_at_iso,
                    expires_at_iso
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    meeting_request_id = excluded.meeting_request_id,
                    target_key = excluded.target_key,
                    invite_token = excluded.invite_token,
                    status = excluded.status,
                    claimed_by_telegram_id = excluded.claimed_by_telegram_id,
                    created_at_iso = excluded.created_at_iso,
                    expires_at_iso = excluded.expires_at_iso
                """,
                (
                    invite.id,
                    invite.meeting_request_id,
                    invite.target_key,
                    invite.invite_token,
                    invite.status,
                    invite.claimed_by_telegram_id,
                    invite.created_at_iso,
                    invite.expires_at_iso,
                ),
            )

    def get(self, request_id: str) -> Optional[MeetingRequest]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM meeting_requests WHERE id = ?",
                (request_id,),
            ).fetchone()
        if row is None:
            return None
        return MeetingRequest(**dict(row))

    def get_pending_invite_by_token(self, invite_token: str) -> Optional[PendingInvite]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM pending_invites WHERE invite_token = ?",
                (invite_token,),
            ).fetchone()
        if row is None:
            return None
        return PendingInvite(**dict(row))

    def get_pending_invite_for_request(self, request_id: str) -> Optional[PendingInvite]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT *
                FROM pending_invites
                WHERE meeting_request_id = ?
                ORDER BY created_at_iso DESC
                LIMIT 1
                """,
                (request_id,),
            ).fetchone()
        if row is None:
            return None
        return PendingInvite(**dict(row))

    def find_active_for_requester(self, requester_id: int) -> Optional[MeetingRequest]:
        return self._find_active("requester_id", requester_id)

    def find_active_for_target(self, target_id: int) -> Optional[MeetingRequest]:
        return self._find_active("target_id", target_id)

    def _find_active(self, key: str, user_id: int) -> Optional[MeetingRequest]:
        if key not in {"requester_id", "target_id"}:
            raise ValueError(f"Unsupported lookup key: {key}")

        placeholders = ", ".join("?" for _ in self._active_states())
        with self._connect() as connection:
            row = connection.execute(
                f"""
                SELECT *
                FROM meeting_requests
                WHERE {key} = ?
                  AND state IN ({placeholders})
                ORDER BY created_at_iso DESC
                LIMIT 1
                """,
                (user_id, *self._active_states()),
            ).fetchone()

        if row is None:
            return None
        return MeetingRequest(**dict(row))

    def cancel_active_for_requester(self, requester_id: int) -> int:
        return self._cancel_active("requester_id", requester_id)

    def cancel_active_for_target(self, target_id: int) -> int:
        return self._cancel_active("target_id", target_id)

    @staticmethod
    def _active_states() -> tuple[str, ...]:
        return (
            MeetingState.AWAITING_REQUESTER_CONFIRMATION.value,
            MeetingState.AWAITING_TARGET_CONNECT.value,
            MeetingState.AWAITING_TARGET_EMAIL.value,
            MeetingState.AWAITING_TARGET_REPLY.value,
            MeetingState.AWAITING_FINAL_CONFIRMATION.value,
            MeetingState.AWAITING_REQUESTER_EMAIL.value,
        )

    def _cancel_active(self, key: str, user_id: int) -> int:
        if key not in {"requester_id", "target_id"}:
            raise ValueError(f"Unsupported cancel key: {key}")

        placeholders = ", ".join("?" for _ in self._active_states())
        with self._connect() as connection:
            request_rows = connection.execute(
                f"""
                SELECT id
                FROM meeting_requests
                WHERE {key} = ?
                  AND state IN ({placeholders})
                """,
                (user_id, *self._active_states()),
            ).fetchall()
            request_ids = [row["id"] for row in request_rows]
            cursor = connection.execute(
                f"""
                UPDATE meeting_requests
                SET state = ?
                WHERE {key} = ?
                  AND state IN ({placeholders})
                """,
                (MeetingState.CANCELLED.value, user_id, *self._active_states()),
            )
            if request_ids:
                invite_placeholders = ", ".join("?" for _ in request_ids)
                connection.execute(
                    f"""
                    UPDATE pending_invites
                    SET status = ?
                    WHERE meeting_request_id IN ({invite_placeholders})
                      AND status = ?
                    """,
                    ("cancelled", *request_ids, "pending"),
                )
            return cursor.rowcount
