import base64
import logging
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

import requests

from config import Settings


logger = logging.getLogger(__name__)


@dataclass
class VoiceTranscript:
    text: str
    provider: str
    language_code: Optional[str] = None
    language_probability: Optional[float] = None


def transcribe_voice_file(
    audio_path: Path,
    settings: Settings,
    keyterms: Optional[Iterable[str]] = None,
) -> Optional[VoiceTranscript]:
    transcript = None
    if settings.elevenlabs_api_key:
        transcript = _transcribe_with_elevenlabs(audio_path, settings, keyterms=keyterms)
        if transcript:
            return transcript
        logger.warning("ElevenLabs transcription failed or returned empty text.")

    if settings.openrouter_api_key:
        return _transcribe_with_openrouter(audio_path, settings)

    return None


def build_elevenlabs_keyterms(
    contacts: Optional[dict[str, dict]],
    extra_terms: Iterable[str] = (),
) -> list[str]:
    candidates: list[str] = []
    if contacts:
        for user in contacts.values():
            display_name = str(user.get("display_name", "")).strip()
            if display_name:
                candidates.append(display_name)

            username = str(user.get("username", "")).strip().lstrip("@")
            if username:
                candidates.append(username)

            for alias in user.get("aliases", []):
                if isinstance(alias, str):
                    candidates.append(alias)

    candidates.extend(extra_terms)

    deduped: dict[str, str] = {}
    for candidate in candidates:
        normalized = _normalize_keyterm(candidate)
        if not normalized:
            continue
        deduped.setdefault(normalized.casefold(), normalized)
        if len(deduped) >= 100:
            break

    return list(deduped.values())


def _normalize_keyterm(value: str) -> str:
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        return ""
    if len(cleaned) >= 50:
        return ""
    if len(cleaned.split()) > 5:
        return ""
    return cleaned


def _transcribe_with_elevenlabs(
    audio_path: Path,
    settings: Settings,
    keyterms: Optional[Iterable[str]] = None,
) -> Optional[VoiceTranscript]:
    data: list[tuple[str, str]] = [
        ("model_id", settings.elevenlabs_stt_model),
        ("diarize", _to_api_bool(settings.elevenlabs_diarize)),
        ("tag_audio_events", _to_api_bool(settings.elevenlabs_tag_audio_events)),
        ("timestamps_granularity", "word"),
    ]
    if settings.elevenlabs_language_code:
        data.append(("language_code", settings.elevenlabs_language_code))

    for term in keyterms or ():
        normalized = _normalize_keyterm(term)
        if normalized:
            data.append(("keyterms", normalized))

    mime_type = mimetypes.guess_type(audio_path.name)[0] or "application/octet-stream"
    try:
        with audio_path.open("rb") as audio_file:
            response = requests.post(
                url=f"{settings.elevenlabs_base_url.rstrip('/')}/v1/speech-to-text",
                headers={"xi-api-key": settings.elevenlabs_api_key},
                params={"enable_logging": _to_api_bool(settings.elevenlabs_enable_logging)},
                data=data,
                files={"file": (audio_path.name, audio_file, mime_type)},
                timeout=180,
            )
        response.raise_for_status()
    except requests.RequestException:
        logger.exception("ElevenLabs transcription request failed.")
        return None

    try:
        payload = response.json()
    except ValueError:
        logger.exception("ElevenLabs response was not valid JSON.")
        return None

    text = str(payload.get("text", "")).strip()
    if not text:
        return None

    return VoiceTranscript(
        text=text,
        provider="elevenlabs",
        language_code=_to_optional_str(payload.get("language_code")),
        language_probability=_to_optional_float(payload.get("language_probability")),
    )


def _transcribe_with_openrouter(audio_path: Path, settings: Settings) -> Optional[VoiceTranscript]:
    if not settings.openrouter_stt_model:
        logger.warning("OPENROUTER_STT_MODEL is not configured.")
        return None

    audio_b64 = base64.b64encode(audio_path.read_bytes()).decode("utf-8")
    payload = {
        "model": settings.openrouter_stt_model,
        "temperature": 0,
        "messages": [
            {
                "role": "system",
                "content": "You transcribe speech exactly. Return transcript text only.",
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "Transcribe this voice note and keep the original language.",
                    },
                    {
                        "type": "input_audio",
                        "input_audio": {
                            "data": audio_b64,
                            "format": audio_path.suffix.lstrip(".") or "ogg",
                        },
                    },
                ],
            },
        ],
    }

    try:
        response = requests.post(
            url=f"{settings.openrouter_base_url.rstrip('/')}/chat/completions",
            headers=_build_openrouter_headers(settings),
            json=payload,
            timeout=90,
        )
        response.raise_for_status()
    except requests.RequestException:
        logger.exception("OpenRouter transcription request failed.")
        return None

    try:
        payload = response.json()
    except ValueError:
        logger.exception("OpenRouter response was not valid JSON.")
        return None

    text = _extract_openrouter_text(payload)
    if not text:
        return None

    return VoiceTranscript(text=text, provider="openrouter")


def _build_openrouter_headers(settings: Settings) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
    }
    if settings.openrouter_site_url:
        headers["HTTP-Referer"] = settings.openrouter_site_url
    if settings.openrouter_app_name:
        headers["X-Title"] = settings.openrouter_app_name
    return headers


def _extract_openrouter_text(payload: dict) -> str:
    choices = payload.get("choices") or []
    if not choices:
        return ""

    message = choices[0].get("message", {})
    content = message.get("content", "")
    if isinstance(content, str):
        return content.strip()

    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if text:
                    parts.append(str(text).strip())
        return " ".join(part for part in parts if part).strip()

    return ""


def _to_api_bool(value: bool) -> str:
    return "true" if value else "false"


def _to_optional_str(value: object) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _to_optional_float(value: object) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
