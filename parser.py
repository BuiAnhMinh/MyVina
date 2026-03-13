import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo


YES_PHRASES = {
    "yes",
    "y",
    "ok",
    "okay",
    "sure",
    "agree",
    "accept",
    "available",
    "free",
    "dong y",
    "duoc nhe",
    "duoc nha",
    "duoc roi",
    "co the",
    "ranh",
    "duoc em",
    "duoc ban",
}
NO_PHRASES = {
    "no",
    "n",
    "not",
    "reject",
    "decline",
    "busy",
    "khong",
    "khong duoc",
    "khong the",
    "khong ranh",
    "ban",
    "tu choi",
    "cancel",
    "stop",
}
INTENT_HINTS = {
    "meet",
    "meeting",
    "schedule",
    "arrange",
    "book",
    "calendar",
    "ask",
    "check",
    "available",
    "availability",
    "hop",
    "cuoc hop",
    "lich",
    "hoi",
    "hen",
    "sap xep",
    "lien he",
    "contact",
}
QUESTION_HINTS = {
    "duoc khong",
    "co ranh khong",
    "available",
    "free",
    "ranh",
}
HONORIFIC_PREFIXES = {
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
TARGET_INTRO_PATTERNS = (
    r"ask",
    r"message",
    r"contact",
    r"call",
    r"ping",
    r"tell",
    r"check with",
    r"hoi",
    r"hỏi",
    r"lien he",
    r"liên hệ",
    r"nhan tin cho",
    r"nhắn tin cho",
    r"bao",
    r"bảo",
)
TARGET_STOP_PATTERNS = (
    r"if",
    r"whether",
    r"can",
    r"could",
    r"would",
    r"available",
    r"availability",
    r"free",
    r"meeting",
    r"meet",
    r"schedule",
    r"about",
    r"for",
    r"at",
    r"luc",
    r"lúc",
    r"vao",
    r"vào",
    r"ngay",
    r"ngày",
    r"today",
    r"tomorrow",
    r"thu",
    r"thứ",
    r"co",
    r"có",
    r"ranh",
    r"duoc",
    r"được",
)
WEEKDAY_ALIASES = {
    "thu 2": 0,
    "thu hai": 0,
    "thu 3": 1,
    "thu ba": 1,
    "thu 4": 2,
    "thu tu": 2,
    "thu 5": 3,
    "thu nam": 3,
    "thu 6": 4,
    "thu sau": 4,
    "thu 7": 5,
    "thu bay": 5,
    "chu nhat": 6,
    "cn": 6,
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}
PM_HINTS = {
    "pm",
    "afternoon",
    "evening",
    "night",
    "chieu",
    "toi",
    "dem",
    "khuya",
    "trua",
    "buoi chieu",
    "buoi toi",
    "buoi trua",
}
AM_HINTS = {"am", "morning", "sang", "buoi sang"}
NUMBER_FILLERS = {"linh", "le"}
NUMBER_WORDS = {
    "khong": 0,
    "mot": 1,
    "hai": 2,
    "ba": 3,
    "bon": 4,
    "tu": 4,
    "nam": 5,
    "lam": 5,
    "sau": 6,
    "bay": 7,
    "tam": 8,
    "chin": 9,
}


@dataclass
class ParsedScheduleRequest:
    intent: str
    target_key: str
    requested_time_iso: str
    raw_text: str


@dataclass
class ParsedCommand:
    intent: str
    target_key: Optional[str]
    target_person: Optional[str]
    candidate_target_names: tuple[str, ...]
    time_expression: Optional[str]
    normalized_time: Optional[str]
    message_goal: Optional[str]
    message_text: Optional[str]
    needs_confirmation: bool
    reason: Optional[str]
    raw_text: str


def _strip_diacritics(text: str) -> str:
    normalized = unicodedata.normalize("NFD", text)
    without_marks = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    return without_marks.replace("đ", "d").replace("Đ", "d")


def normalize_text(text: str) -> str:
    lowered = text.strip().lower()
    no_diacritics = _strip_diacritics(lowered)
    return re.sub(r"\s+", " ", no_diacritics)


def _has_phrase(value: str, phrase: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", value))


def _has_any_phrase(value: str, phrases: set[str]) -> bool:
    return any(_has_phrase(value, phrase) for phrase in phrases)


def _expand_alias_variants(value: str) -> set[str]:
    normalized = normalize_text(value)
    if not normalized:
        return set()

    variants = {normalized}
    words = normalized.split()
    while words and words[0] in HONORIFIC_PREFIXES:
        words = words[1:]
        if words:
            variants.add(" ".join(words))
    return {variant for variant in variants if variant}


def _collect_contact_aliases(
    contacts: Optional[dict[str, dict]],
) -> tuple[
    list[tuple[str, str, int]],
    dict[str, str],
    dict[str, set[str]],
    dict[str, set[str]],
]:
    alias_entries: list[tuple[str, str, int]] = []
    username_lookup: dict[str, str] = {}
    explicit_lookup: dict[str, set[str]] = {}
    token_lookup: dict[str, set[str]] = {}
    if contacts:
        for key, user in contacts.items():
            aliases: set[str] = {key}
            display_name = str(user.get("display_name", "")).strip()
            if display_name:
                aliases.add(display_name)
            username = str(user.get("username", "")).strip().lstrip("@")
            if username:
                aliases.add(username)
                username_lookup[normalize_text(username)] = key
            for alias in user.get("aliases", []):
                if isinstance(alias, str):
                    aliases.add(alias)

            normalized_aliases: set[str] = set()
            for alias in aliases:
                if not alias:
                    continue
                normalized_aliases.update(_expand_alias_variants(alias))
            for alias in normalized_aliases:
                if len(alias) >= 2:
                    explicit_lookup.setdefault(alias, set()).add(key)

            token_sources = [display_name] + [str(alias) for alias in user.get("aliases", [])]
            for source in token_sources:
                for variant in _expand_alias_variants(source):
                    for token in variant.split():
                        if len(token) < 3:
                            continue
                        token_lookup.setdefault(token, set()).add(key)

        for alias, keys in explicit_lookup.items():
            for key in keys:
                alias_entries.append((alias, key, 1))

        for token, keys in token_lookup.items():
            if len(keys) == 1:
                alias_entries.append((token, next(iter(keys)), 2))

    # Deduplicate while preserving the best priority for each alias->key pair.
    dedup: dict[tuple[str, str], int] = {}
    for alias, key, priority in alias_entries:
        if not alias:
            continue
        pair = (alias, key)
        if pair not in dedup or priority < dedup[pair]:
            dedup[pair] = priority

    resolved_entries = [(alias, key, priority) for (alias, key), priority in dedup.items()]
    return resolved_entries, username_lookup, explicit_lookup, token_lookup


def find_target_keys(value: str, contacts: Optional[dict[str, dict]] = None) -> list[str]:
    normalized = normalize_text(value)
    alias_entries, username_lookup, _, _ = _collect_contact_aliases(contacts)

    username_hits: list[tuple[int, str]] = []
    for match in re.finditer(r"@([a-zA-Z0-9_]{3,})", value):
        username = normalize_text(match.group(1))
        key = username_lookup.get(username)
        if key:
            username_hits.append((match.start(), key))
    if username_hits:
        username_hits.sort(key=lambda x: x[0])
        return [username_hits[0][1]]

    matches: list[tuple[int, int, int, str]] = []
    for alias, key, priority in alias_entries:
        match = re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", normalized)
        if match:
            matches.append((priority, match.start(), -len(alias), key))
    if not matches:
        return []

    matches.sort()
    best_signature = matches[0][:3]
    resolved_keys: list[str] = []
    for priority, position, alias_length, key in matches:
        if (priority, position, alias_length) != best_signature:
            break
        if key not in resolved_keys:
            resolved_keys.append(key)
    return resolved_keys


def extract_target_key(value: str, contacts: Optional[dict[str, dict]] = None) -> str:
    matches = find_target_keys(value, contacts=contacts)
    if len(matches) != 1:
        return ""
    return matches[0]


def _clean_target_person_candidate(value: str) -> Optional[str]:
    cleaned = re.sub(r"\s+", " ", value).strip(" \t\r\n,.;:!?-")
    cleaned = re.sub(r"^(?:cho|with)\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip(" \t\r\n,.;:!?-")
    if not cleaned:
        return None
    if len(cleaned) < 2:
        return None
    if len(cleaned.split()) > 6:
        return None
    return cleaned


def _extract_target_person_from_text(text: str) -> Optional[str]:
    username_match = re.search(r"@([a-zA-Z0-9_]{3,})", text)
    if username_match:
        return _clean_target_person_candidate(username_match.group(1))

    intro_pattern = "|".join(TARGET_INTRO_PATTERNS)
    stop_pattern = "|".join(TARGET_STOP_PATTERNS)
    patterns = (
        rf"(?:^|\b)(?:{intro_pattern})\s+(?P<name>.+?)(?=\s+(?:{stop_pattern})\b|[?.!,]|$)",
        rf"(?:^|\b)(?:with|cho)\s+(?P<name>.+?)(?=\s+(?:{stop_pattern})\b|[?.!,]|$)",
    )

    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if not match:
            continue
        candidate = _clean_target_person_candidate(match.group("name"))
        if candidate:
            return candidate

    return None


def extract_target_person_candidate(
    text: str,
    contacts: Optional[dict[str, dict]] = None,
) -> Optional[str]:
    target_keys = find_target_keys(text, contacts=contacts)
    if len(target_keys) == 1 and contacts:
        contact = contacts.get(target_keys[0])
        if contact:
            display_name = str(contact.get("display_name", "")).strip()
            return display_name or target_keys[0]
        return target_keys[0]

    return _extract_target_person_from_text(text)


def find_ambiguous_target_keys(
    text: str,
    contacts: Optional[dict[str, dict]] = None,
) -> tuple[str, ...]:
    if not contacts:
        return ()

    direct_matches = find_target_keys(text, contacts=contacts)
    if len(direct_matches) > 1:
        return tuple(direct_matches)
    if direct_matches:
        return ()

    target_person = _extract_target_person_from_text(text)
    if not target_person:
        return ()

    _, _, explicit_lookup, token_lookup = _collect_contact_aliases(contacts)
    candidate_keys: list[str] = []
    for variant in _expand_alias_variants(target_person):
        explicit_keys = explicit_lookup.get(variant, set())
        if len(explicit_keys) > 1:
            for key in sorted(explicit_keys):
                if key not in candidate_keys:
                    candidate_keys.append(key)
        for token in variant.split():
            if len(token) < 3:
                continue
            token_keys = token_lookup.get(token, set())
            if len(token_keys) > 1:
                for key in sorted(token_keys):
                    if key not in candidate_keys:
                        candidate_keys.append(key)

    return tuple(candidate_keys)


def parse_yes_no(text: str) -> Optional[bool]:
    value = normalize_text(text)
    has_yes = _has_any_phrase(value, YES_PHRASES) or bool(re.search(r"(?<!khong )\bduoc\b", value))
    has_no = _has_any_phrase(value, NO_PHRASES)
    if has_yes and not has_no:
        return True
    if has_no and not has_yes:
        return False
    return None


def _detect_date(value: str, now: datetime) -> tuple[date, bool]:
    explicit_date = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", value)
    if explicit_date:
        day = int(explicit_date.group(1))
        month = int(explicit_date.group(2))
        year_group = explicit_date.group(3)
        year = now.year
        if year_group:
            year = int(year_group)
            if year < 100:
                year += 2000
        try:
            detected = date(year=year, month=month, day=day)
        except ValueError:
            detected = now.date()
        if not year_group and detected < now.date():
            try:
                detected = date(year=year + 1, month=month, day=day)
            except ValueError:
                detected = now.date()
        return detected, True

    if _has_phrase(value, "day after tomorrow") or _has_phrase(value, "ngay kia") or _has_phrase(value, "mot"):
        return now.date() + timedelta(days=2), True
    if _has_phrase(value, "tomorrow") or _has_phrase(value, "ngay mai") or _has_phrase(value, "mai"):
        return now.date() + timedelta(days=1), True
    if _has_phrase(value, "today") or _has_phrase(value, "hom nay"):
        return now.date(), True

    weekday_matches: list[tuple[int, int]] = []
    for label, weekday in WEEKDAY_ALIASES.items():
        match = re.search(rf"(?<!\w){re.escape(label)}(?!\w)", value)
        if match:
            weekday_matches.append((match.start(), weekday))
    if weekday_matches:
        weekday_matches.sort(key=lambda x: x[0])
        target_weekday = weekday_matches[0][1]
        days_ahead = (target_weekday - now.weekday()) % 7
        return now.date() + timedelta(days=days_ahead), True

    return now.date(), False


def _extract_time_parts(value: str) -> Optional[tuple[int, int, Optional[str]]]:
    candidates: list[tuple[int, int, int, int, Optional[str]]] = []

    for match in re.finditer(r"\b(?P<h>\d{1,2})(?::(?P<m>\d{1,2}))?\s*(?P<meridiem>am|pm)\b", value):
        candidates.append((match.start(), 4, int(match.group("h")), int(match.group("m") or 0), match.group("meridiem")))

    for match in re.finditer(r"\b(?P<h>\d{1,2})\s*[:h\.]\s*(?P<m>\d{1,2})\b", value):
        candidates.append((match.start(), 3, int(match.group("h")), int(match.group("m")), None))

    for match in re.finditer(r"\b(?P<h>\d{1,2})\s*h\b", value):
        candidates.append((match.start(), 2, int(match.group("h")), 0, None))

    for match in re.finditer(r"\b(?P<h>\d{1,2})\s*(?:gio|hour)\s*(?P<m>\d{1,2})?\b", value):
        candidates.append((match.start(), 2, int(match.group("h")), int(match.group("m") or 0), None))

    for match in re.finditer(r"\b(?P<h>\d{1,2})\s*ruoi\b", value):
        candidates.append((match.start(), 2, int(match.group("h")), 30, None))

    for start, specificity, hour, minute in _extract_spoken_time_candidates(value):
        candidates.append((start, specificity, hour, minute, None))

    if not candidates:
        return None

    # Pick the latest mentioned time, and prefer more specific matches when overlap.
    candidates.sort(key=lambda item: (item[0], item[1]))
    _, _, hour, minute, meridiem = candidates[-1]
    return hour, minute, meridiem


def _extract_spoken_time_candidates(value: str) -> list[tuple[int, int, int, int]]:
    tokens = [
        (match.group(0), match.start(), match.end())
        for match in re.finditer(r"\b\w+\b", value)
    ]
    candidates: list[tuple[int, int, int, int]] = []

    for index, (token, _, _) in enumerate(tokens):
        if token not in {"gio", "hour"}:
            continue

        hour_match = _find_number_before(tokens, index, max_tokens=4, max_value=23)
        if not hour_match:
            continue

        hour, hour_start = hour_match
        minute = 0
        specificity = 2

        if index + 1 < len(tokens) and tokens[index + 1][0] == "ruoi":
            minute = 30
            specificity = 3
        else:
            minute_match = _find_number_after(tokens, index + 1, max_tokens=4, max_value=59)
            if minute_match:
                minute, _ = minute_match
                specificity = 3

        candidates.append((tokens[hour_start][1], specificity, hour, minute))

    return candidates


def _find_number_before(
    tokens: list[tuple[str, int, int]],
    end_index: int,
    max_tokens: int,
    max_value: int,
) -> Optional[tuple[int, int]]:
    best: Optional[tuple[int, int, int]] = None
    start_index = max(0, end_index - max_tokens)

    for index in range(start_index, end_index):
        phrase = [token for token, _, _ in tokens[index:end_index]]
        value = _parse_spoken_number(phrase)
        if value is None or value > max_value:
            continue
        length = end_index - index
        if best is None or length > best[2]:
            best = (value, index, length)

    if not best:
        return None
    return best[0], best[1]


def _find_number_after(
    tokens: list[tuple[str, int, int]],
    start_index: int,
    max_tokens: int,
    max_value: int,
) -> Optional[tuple[int, int]]:
    best: Optional[tuple[int, int, int]] = None
    end_limit = min(len(tokens), start_index + max_tokens)

    for end_index in range(start_index + 1, end_limit + 1):
        phrase = [token for token, _, _ in tokens[start_index:end_index]]
        value = _parse_spoken_number(phrase)
        if value is None or value > max_value:
            continue
        length = end_index - start_index
        if best is None or length > best[2]:
            best = (value, end_index, length)

    if not best:
        return None
    return best[0], best[1]


def _parse_spoken_number(tokens: list[str]) -> Optional[int]:
    if not tokens:
        return None

    if len(tokens) == 1:
        if tokens[0] == "muoi":
            return 10
        return NUMBER_WORDS.get(tokens[0])

    if len(tokens) == 2 and tokens[0] in NUMBER_FILLERS:
        return NUMBER_WORDS.get(tokens[1])

    if tokens[0] == "muoi":
        if len(tokens) == 2:
            unit = NUMBER_WORDS.get(tokens[1])
            if unit is not None:
                return 10 + unit
            return None
        if len(tokens) == 3 and tokens[1] in NUMBER_FILLERS:
            unit = NUMBER_WORDS.get(tokens[2])
            if unit is not None:
                return 10 + unit
        return None

    tens = NUMBER_WORDS.get(tokens[0])
    if tens is None or len(tokens) < 2 or tokens[1] != "muoi":
        return None

    value = tens * 10
    if len(tokens) == 2:
        return value
    if len(tokens) == 3:
        unit = NUMBER_WORDS.get(tokens[2])
        if unit is not None:
            return value + unit
        if tokens[2] in NUMBER_FILLERS:
            return value
        return None
    if len(tokens) == 4 and tokens[2] in NUMBER_FILLERS:
        unit = NUMBER_WORDS.get(tokens[3])
        if unit is not None:
            return value + unit

    return None


def _apply_meridiem_hints(value: str, hour: int, meridiem: Optional[str]) -> int:
    if meridiem == "pm" and hour < 12:
        return hour + 12
    if meridiem == "am" and hour == 12:
        return 0
    if meridiem:
        return hour

    has_pm_hint = _has_any_phrase(value, PM_HINTS)
    has_am_hint = _has_any_phrase(value, AM_HINTS)
    has_midnight_hint = _has_any_phrase(value, {"dem", "khuya", "midnight"})

    if has_midnight_hint and hour == 12:
        return 0
    if has_pm_hint and not has_am_hint and hour < 12:
        return hour + 12
    if has_am_hint and not has_pm_hint and hour == 12:
        return 0
    if _should_default_vietnamese_clock_time_to_pm(value, hour):
        return hour + 12
    return hour


def _should_default_vietnamese_clock_time_to_pm(value: str, hour: int) -> bool:
    if hour < 1 or hour > 7:
        return False
    if _has_any_phrase(value, PM_HINTS) or _has_any_phrase(value, AM_HINTS):
        return False

    # In Vietnamese scheduling/chat context, bare "5h", "6h30", or "5 gio"
    # usually refers to the afternoon/evening slot rather than early morning.
    vietnamese_clock_patterns = (
        r"\b\d{1,2}\s*h\b",
        r"\b\d{1,2}\s*[:h\.]\s*\d{1,2}\b",
        r"\b\d{1,2}\s*gio(?:\s+\d{1,2})?\b",
        r"\b(?:khong|mot|hai|ba|bon|tu|nam|lam|sau|bay)\s+gio\b",
    )
    return any(re.search(pattern, value) for pattern in vietnamese_clock_patterns)


def _extract_time_expression(text: str) -> Optional[str]:
    value = normalize_text(text)
    segments: list[tuple[int, int, str]] = []

    for match in re.finditer(
        r"\b\d{1,2}(?::\d{1,2})?\s*(?:am|pm|h|gio|hour)?(?:\s*\d{1,2})?\b",
        value,
    ):
        segments.append((match.start(), match.end(), match.group(0).strip()))

    date_hints = [
        "hom nay",
        "ngay mai",
        "ngay kia",
        "mai",
        "mot",
        "today",
        "tomorrow",
        "day after tomorrow",
    ]
    date_hints.extend(WEEKDAY_ALIASES.keys())
    date_hints = sorted(set(date_hints), key=len, reverse=True)

    for hint in date_hints:
        for match in re.finditer(rf"(?<!\w){re.escape(hint)}(?!\w)", value):
            start, end = match.span()
            if any(not (end <= existing_start or start >= existing_end) for existing_start, existing_end, _ in segments):
                continue
            segments.append((start, end, match.group(0).strip()))

    if not segments:
        return None

    ordered_parts: list[str] = []
    seen: set[str] = set()
    for _, _, segment in sorted(segments, key=lambda item: item[0]):
        if segment not in seen:
            ordered_parts.append(segment)
            seen.add(segment)

    return " ".join(ordered_parts) or None


def parse_demo_time(text: str, timezone: str, now: Optional[datetime] = None) -> Optional[str]:
    value = normalize_text(text)
    zone = ZoneInfo(timezone)
    if now is None:
        now = datetime.now(zone)
    else:
        now = now.astimezone(zone)

    date_part, has_explicit_date = _detect_date(value, now)
    parsed_time = _extract_time_parts(value)
    if not parsed_time:
        return None

    hour, minute, meridiem = parsed_time
    hour = _apply_meridiem_hints(value, hour, meridiem)

    if hour > 23 or minute > 59:
        return None

    dt = datetime(
        year=date_part.year,
        month=date_part.month,
        day=date_part.day,
        hour=hour,
        minute=minute,
        tzinfo=zone,
    )

    # If the user omitted a day and the time already passed, assume next day.
    if not has_explicit_date and dt <= now:
        dt += timedelta(days=1)

    return dt.isoformat()


def _looks_like_schedule_intent(value: str, text: str) -> bool:
    if _has_any_phrase(value, INTENT_HINTS):
        return True
    if _has_any_phrase(value, QUESTION_HINTS):
        return True
    return "?" in text


def parse_command(
    text: str,
    timezone: str,
    contacts: Optional[dict[str, dict]] = None,
) -> ParsedCommand:
    normalized = normalize_text(text)
    target_key = extract_target_key(text, contacts=contacts) or None
    normalized_time = parse_demo_time(text, timezone=timezone)
    time_expression = _extract_time_expression(text)
    target_person = extract_target_person_candidate(text, contacts=contacts)
    ambiguous_target_keys = find_ambiguous_target_keys(text, contacts=contacts)
    candidate_target_names = tuple(
        str((contacts or {}).get(key, {}).get("display_name") or key)
        for key in ambiguous_target_keys
    )

    looks_like_schedule = _looks_like_schedule_intent(normalized, text)
    if looks_like_schedule and candidate_target_names and not target_key:
        return ParsedCommand(
            intent="ask_availability",
            target_key=None,
            target_person=target_person,
            candidate_target_names=candidate_target_names,
            time_expression=time_expression,
            normalized_time=normalized_time,
            message_goal="ask whether available for a meeting",
            message_text=None,
            needs_confirmation=True,
            reason="ambiguous_target",
            raw_text=text,
        )

    if (target_key or target_person) and normalized_time and looks_like_schedule:
        return ParsedCommand(
            intent="ask_availability",
            target_key=target_key,
            target_person=target_person,
            candidate_target_names=(),
            time_expression=time_expression,
            normalized_time=normalized_time,
            message_goal="ask whether available for a meeting",
            message_text=None,
            needs_confirmation=False,
            reason=None,
            raw_text=text,
        )

    if (target_key or target_person) and normalized_time:
        return ParsedCommand(
            intent="ask_availability",
            target_key=target_key,
            target_person=target_person,
            candidate_target_names=(),
            time_expression=time_expression,
            normalized_time=normalized_time,
            message_goal="ask whether available for a meeting",
            message_text=None,
            needs_confirmation=True,
            reason="confirm_intent",
            raw_text=text,
        )

    if looks_like_schedule and (target_key or target_person):
        return ParsedCommand(
            intent="ask_availability",
            target_key=target_key,
            target_person=target_person,
            candidate_target_names=(),
            time_expression=time_expression,
            normalized_time=None,
            message_goal="ask whether available for a meeting",
            message_text=None,
            needs_confirmation=True,
            reason="missing_time",
            raw_text=text,
        )

    if looks_like_schedule and normalized_time:
        return ParsedCommand(
            intent="ask_availability",
            target_key=None,
            target_person=None,
            candidate_target_names=(),
            time_expression=time_expression,
            normalized_time=normalized_time,
            message_goal="ask whether available for a meeting",
            message_text=None,
            needs_confirmation=True,
            reason="missing_target",
            raw_text=text,
        )

    if looks_like_schedule:
        return ParsedCommand(
            intent="ask_availability",
            target_key=None,
            target_person=None,
            candidate_target_names=(),
            time_expression=time_expression,
            normalized_time=None,
            message_goal="ask whether available for a meeting",
            message_text=None,
            needs_confirmation=True,
            reason="missing_target_and_time",
            raw_text=text,
        )

    return ParsedCommand(
        intent="unsupported",
        target_key=None,
        target_person=None,
        candidate_target_names=(),
        time_expression=time_expression,
        normalized_time=normalized_time,
        message_goal=None,
        message_text=None,
        needs_confirmation=True,
        reason="unsupported",
        raw_text=text,
    )


def extract_schedule_request(
    text: str, timezone: str, contacts: Optional[dict[str, dict]] = None
) -> Optional[ParsedScheduleRequest]:
    command = parse_command(text, timezone=timezone, contacts=contacts)
    if command.intent != "ask_availability":
        return None
    if not command.target_key or not command.normalized_time:
        return None

    return ParsedScheduleRequest(
        intent="schedule_meeting",
        target_key=command.target_key,
        requested_time_iso=command.normalized_time,
        raw_text=text,
    )


def _same_slot(time_a_iso: str, time_b_iso: str, timezone: str) -> bool:
    zone = ZoneInfo(timezone)
    time_a = datetime.fromisoformat(time_a_iso).astimezone(zone).replace(second=0, microsecond=0)
    time_b = datetime.fromisoformat(time_b_iso).astimezone(zone).replace(second=0, microsecond=0)
    return time_a == time_b


def _mentions_date_hint(value: str) -> bool:
    if re.search(r"\b\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\b", value):
        return True
    if any(
        _has_phrase(value, hint)
        for hint in ("today", "tomorrow", "day after tomorrow", "hom nay", "ngay mai", "ngay kia", "mot", "mai")
    ):
        return True
    return any(_has_phrase(value, label) for label in WEEKDAY_ALIASES)


def _align_to_requested_date(proposed_iso: str, requested_iso: str, timezone: str) -> str:
    zone = ZoneInfo(timezone)
    proposed_dt = datetime.fromisoformat(proposed_iso).astimezone(zone)
    requested_dt = datetime.fromisoformat(requested_iso).astimezone(zone)
    aligned_dt = proposed_dt.replace(
        year=requested_dt.year,
        month=requested_dt.month,
        day=requested_dt.day,
    )
    return aligned_dt.isoformat()


def parse_target_reply(
    text: str, timezone: str, requested_time_iso: Optional[str] = None
) -> tuple[str, Optional[str]]:
    """Return (action, proposed_time_iso). action in {accept, counter, reject, unknown}."""
    decision = parse_yes_no(text)
    proposed = parse_demo_time(text, timezone=timezone)
    value = normalize_text(text)

    if proposed and requested_time_iso and not _mentions_date_hint(value):
        proposed = _align_to_requested_date(proposed, requested_time_iso, timezone)

    if proposed:
        if decision is False and requested_time_iso and _same_slot(proposed, requested_time_iso, timezone):
            return "reject", None
        if requested_time_iso and _same_slot(proposed, requested_time_iso, timezone):
            return "accept", None
        return "counter", proposed

    if decision is True:
        return "accept", None
    if decision is False:
        return "reject", None

    return "unknown", None
