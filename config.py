from dataclasses import dataclass
import os
from pathlib import Path
from typing import Optional

try:
    from dotenv import find_dotenv, load_dotenv
except ImportError:
    def find_dotenv(*, usecwd: bool = True) -> str:
        start = Path.cwd() if usecwd else Path(__file__).resolve().parent
        for base in (start, *start.parents):
            candidate = base / ".env"
            if candidate.exists():
                return str(candidate)
        return ""

    def load_dotenv(_path: Optional[str] = None) -> bool:
        if not _path:
            return False

        path = Path(_path)
        if not path.exists():
            return False

        loaded = False
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue

            name, value = line.split("=", 1)
            name = name.strip()
            if not name:
                continue

            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                value = value[1:-1]
            os.environ.setdefault(name, value)
            loaded = True

        return loaded


_DOTENV_PATH = find_dotenv(usecwd=True)
load_dotenv(_DOTENV_PATH or None)
_ENV_BASE_DIR = Path(_DOTENV_PATH).resolve().parent if _DOTENV_PATH else Path.cwd()
_APP_BASE_DIR = Path(__file__).resolve().parent


@dataclass
class Settings:
    telegram_bot_token: str
    elevenlabs_api_key: str
    elevenlabs_base_url: str
    elevenlabs_stt_model: str
    elevenlabs_language_code: str
    elevenlabs_diarize: bool
    elevenlabs_tag_audio_events: bool
    elevenlabs_enable_logging: bool
    elevenlabs_keyterms: tuple[str, ...]
    openrouter_api_key: str
    openrouter_base_url: str
    openrouter_stt_model: str
    openrouter_site_url: str
    openrouter_app_name: str
    timezone: str
    database_path: str
    google_credentials_path: str
    google_token_path: str
    google_calendar_id: str


def _get_bool_env(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _get_csv_env(name: str) -> tuple[str, ...]:
    raw = os.getenv(name, "")
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _resolve_env_path(name: str, default: str) -> str:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return str((_APP_BASE_DIR / default).resolve())
    raw = raw.strip()
    path = Path(raw)
    if path.is_absolute():
        return str(path)
    return str((_ENV_BASE_DIR / path).resolve())


def load_settings() -> Settings:
    return Settings(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
        elevenlabs_api_key=os.getenv("ELEVENLABS_API_KEY", ""),
        elevenlabs_base_url=os.getenv("ELEVENLABS_BASE_URL", "https://api.elevenlabs.io"),
        elevenlabs_stt_model=os.getenv("ELEVENLABS_STT_MODEL", "scribe_v2"),
        elevenlabs_language_code=os.getenv("ELEVENLABS_LANGUAGE_CODE", "vie"),
        elevenlabs_diarize=_get_bool_env("ELEVENLABS_DIARIZE", False),
        elevenlabs_tag_audio_events=_get_bool_env("ELEVENLABS_TAG_AUDIO_EVENTS", False),
        elevenlabs_enable_logging=_get_bool_env("ELEVENLABS_ENABLE_LOGGING", True),
        elevenlabs_keyterms=_get_csv_env("ELEVENLABS_KEYTERMS"),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", ""),
        openrouter_base_url=os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        openrouter_stt_model=os.getenv("OPENROUTER_STT_MODEL", "openai/gpt-4o-mini"),
        openrouter_site_url=os.getenv("OPENROUTER_SITE_URL", ""),
        openrouter_app_name=os.getenv("OPENROUTER_APP_NAME", "MyVina Demo"),
        timezone=os.getenv("TIMEZONE", "Asia/Ho_Chi_Minh"),
        database_path=_resolve_env_path("DATABASE_PATH", "myvina.sqlite3"),
        google_credentials_path=_resolve_env_path("GOOGLE_CREDENTIALS_PATH", "credentials.json"),
        google_token_path=_resolve_env_path("GOOGLE_TOKEN_PATH", "token.json"),
        google_calendar_id=os.getenv("GOOGLE_CALENDAR_ID", "primary"),
    )
