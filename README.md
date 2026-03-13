# MyVina Demo Bot

Minimal vertical-slice scaffold for the demo flow:

1. Requester sends voice/text meeting request.
2. Bot transcribes voice with ElevenLabs batch STT, parses into a structured command, and asks requester to confirm.
3. Bot contacts target user through Telegram.
4. Target can accept or counter with one new time.
5. Requester gives final confirmation.
6. Bot creates a Google Calendar event and sends summary.

If the target user is known in the directory but has not connected their Telegram account yet,
the bot now generates a one-time deep link and resumes the workflow after that user presses Start.

The runtime now uses a SQLite database for both the user directory and meeting workflow state.
`demo_users.json` is only a legacy seed source, not the live store.

## Project layout

```
bot.py
directory.py
state.py
parser.py
calendar_service.py
config.py
requirements.txt
seed_directory.py
.env.example
```

## Quick start

1. Create virtual env and install deps:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

2. Copy env template:

```bash
cp .env.example .env
```

3. Fill required values in `.env`:
- `TELEGRAM_BOT_TOKEN`
- `ELEVENLABS_API_KEY` (primary voice transcription path)
- `DATABASE_PATH` (optional, defaults to `myvina.sqlite3`)
- Google credentials paths (for calendar creation)
- Optional fallback: `OPENROUTER_API_KEY` and `OPENROUTER_STT_MODEL`

4. Optional: import the legacy demo user file once:

```bash
python seed_directory.py demo_users.json
```

   - Optional but recommended per user in the seed file: `username`, `aliases`, `email`.
   - These names and aliases are stored in SQLite and reused as ElevenLabs keyterms.
   - This step is no longer required for brand-new recipients. The bot can now create a placeholder person automatically from the request text and generate an invite link.

5. Run:

```bash
python bot.py
```

6. Optional reset during testing:

```bash
/reset
```

## Deployment

For the Ubuntu server deployment flow for this repo, see `DEPLOY.md`.

## Notes

- This scaffold is intentionally narrow for demo speed.
- Voice notes are downloaded from Telegram and sent to ElevenLabs `scribe_v2` as batch STT.
- The parser layer is separate from STT. It converts transcript/text into a structured `ask_availability` command before the meeting workflow starts.
- The bot no longer reads `demo_users.json` at runtime. Seed once, then use the SQLite directory.
- If a target user has no `telegram_id` yet, the bot returns a deep link and waits for that user to connect through `/start <invite_token>`.
- If a target user is not in the directory yet, the bot creates a placeholder record automatically from the mentioned name and still returns a deep link.
- If a participant is missing `email`, the bot now asks for that work email once and stores it in SQLite before using Google Calendar attendees.
- If ElevenLabs is not configured, the old OpenRouter transcription path is still available as a fallback.
- It supports one intent (`schedule_meeting`) and one counter-offer round.
- Input parsing supports both English and Vietnamese patterns for:
  - Target detection from contact name, username (`@username`), and aliases.
  - Time phrases like `5pm tomorrow`, `17h`, `6h30 ngay mai`, `thu 6 luc 3pm`.
- Target replies can be natural text (`duoc`, `khong`, or a proposed new time).
- Google Calendar creation requires a valid `credentials.json` and OAuth setup.
