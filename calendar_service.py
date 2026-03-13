from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from config import Settings


SCOPES = ["https://www.googleapis.com/auth/calendar"]


class CalendarService:
    def __init__(self, settings: Settings):
        self.settings = settings

    def ensure_credentials(self) -> str:
        self._get_credentials()
        return self.settings.google_token_path

    def _get_credentials(self) -> Credentials:
        token_path = Path(self.settings.google_token_path)
        credentials_path = Path(self.settings.google_credentials_path)
        creds = None

        if token_path.exists():
            creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                if not credentials_path.exists():
                    raise RuntimeError(
                        f"Google credentials file not found at {credentials_path}. "
                        "Set GOOGLE_CREDENTIALS_PATH in .env."
                    )
                flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
                creds = flow.run_local_server(port=0)
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(creds.to_json())
        return creds

    def create_meeting_event(
        self,
        summary: str,
        start_time_iso: str,
        attendee_emails: list[str],
        participants: list[str] | None = None,
        duration_minutes: int = 30,
    ) -> dict:
        creds = self._get_credentials()
        service = build("calendar", "v3", credentials=creds)

        start_dt = datetime.fromisoformat(start_time_iso)
        end_dt = start_dt + timedelta(minutes=duration_minutes)
        timezone = self.settings.timezone
        participants = participants or []
        attendee_emails = list(dict.fromkeys(email for email in attendee_emails if email))

        description = "Meeting scheduled by MyVina bot."
        if participants:
            description += f"\nParticipants: {', '.join(participants)}"

        body = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": start_dt.isoformat(), "timeZone": timezone},
            "end": {"dateTime": end_dt.isoformat(), "timeZone": timezone},
            "attendees": [{"email": email} for email in attendee_emails],
            "conferenceData": {
                "createRequest": {
                    "requestId": str(uuid4()),
                    "conferenceSolutionKey": {"type": "hangoutsMeet"},
                }
            },
        }

        event = (
            service.events()
            .insert(
                calendarId=self.settings.google_calendar_id,
                body=body,
                conferenceDataVersion=1,
                sendUpdates="all",
            )
            .execute()
        )
        return event
