import asyncio
import logging
import re
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from telegram import Update
from telegram.error import BadRequest, Forbidden
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from calendar_service import CalendarService
from config import Settings, load_settings
from directory import SqliteDirectoryStore
from parser import ParsedCommand, normalize_text, parse_command, parse_target_reply, parse_yes_no
from state import MeetingRequest, MeetingState, PendingInvite, SqliteStateStore
from transcription import VoiceTranscript, build_elevenlabs_keyterms, transcribe_voice_file


logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)
EMAIL_PATTERN = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)


class MyVinaDemoBot:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.directory_store = SqliteDirectoryStore(settings.database_path)
        self.state_store = SqliteStateStore(settings.database_path)
        self.users: dict[str, dict] = {}
        self.has_voice_transcriber = bool(
            settings.elevenlabs_api_key or settings.openrouter_api_key
        )
        self.transcription_keyterms: list[str] = []
        self.calendar = CalendarService(settings)
        self.bot_username: Optional[str] = None
        self._refresh_users()

    def _refresh_users(self) -> None:
        self.users = self.directory_store.load_contacts()
        self.transcription_keyterms = build_elevenlabs_keyterms(
            self.users, self.settings.elevenlabs_keyterms
        )

    def _find_user_by_telegram_id(self, user_id: int) -> Optional[dict]:
        return self.directory_store.find_by_telegram_id(user_id)

    def _telegram_display_name(self, update: Update) -> str:
        telegram_user = update.effective_user
        if telegram_user is None:
            return ""

        parts = [telegram_user.first_name or "", telegram_user.last_name or ""]
        display_name = " ".join(part.strip() for part in parts if part and part.strip()).strip()
        if display_name:
            return display_name

        username = str(telegram_user.username or "").strip()
        if username:
            return username

        return f"Telegram User {telegram_user.id}"

    def _ensure_sender_connected(self, update: Update) -> dict:
        telegram_user = update.effective_user
        if telegram_user is None:
            raise RuntimeError("Missing effective user in update.")

        connected_user = self.directory_store.ensure_telegram_user(
            telegram_id=telegram_user.id,
            display_name=self._telegram_display_name(update),
            username=str(telegram_user.username or "").strip(),
        )
        self._refresh_users()
        return connected_user

    async def _get_bot_username(self, update: Update) -> str:
        if self.bot_username:
            return self.bot_username

        me = await update.get_bot().get_me()
        username = str(me.username or "").strip()
        if not username:
            raise RuntimeError("Bot username is unavailable.")
        self.bot_username = username
        return username

    async def _build_invite_link(self, update: Update, invite_token: str) -> str:
        username = await self._get_bot_username(update)
        return f"https://t.me/{username}?start={invite_token}"

    @staticmethod
    def _generate_invite_token() -> str:
        return f"invite_{secrets.token_urlsafe(18).rstrip('=')}"

    @staticmethod
    def _invite_is_expired(invite: PendingInvite) -> bool:
        expires_at = datetime.fromisoformat(invite.expires_at_iso)
        return expires_at <= datetime.now(timezone.utc)

    async def _send_target_prompt(
        self,
        update: Update,
        request: MeetingRequest,
        *,
        chat_id: int,
    ) -> None:
        time_text = _format_time(request.requested_time_iso)
        prompt = (
            f"Chào {request.target_name}, MyVina đang đại diện {request.requester_name}.\n"
            f"Bạn có thể họp lúc {time_text} không?\n"
            "Hãy trả lời tự nhiên như: 'được', 'không được', hoặc đề xuất thời gian khác "
            "(ví dụ: '6h30 ngày mai được')."
        )
        await update.get_bot().send_message(chat_id=chat_id, text=prompt)

    def _resolve_target_contact(self, parsed: ParsedCommand) -> Optional[dict]:
        if parsed.target_key:
            target = self.users.get(parsed.target_key)
            if target:
                payload = dict(target)
                payload["key"] = parsed.target_key
                return payload

        if not parsed.target_person:
            return None

        target = self.directory_store.create_placeholder_user(
            parsed.target_person,
            aliases=[parsed.target_person],
        )
        self._refresh_users()
        return target

    def _get_user_email(self, user_key: str) -> str:
        user = self.users.get(user_key) or {}
        return str(user.get("email", "")).strip()

    def _contacts_for_requester(self, requester_key: str) -> dict[str, dict]:
        return {
            key: value
            for key, value in self.users.items()
            if key != requester_key
        }

    def _matches_requester_identity(
        self,
        requester: dict,
        target_person: Optional[str],
    ) -> bool:
        normalized_target = normalize_text(target_person or "")
        if not normalized_target:
            return False

        candidates = {
            str(requester.get("key", "")).strip(),
            str(requester.get("display_name", "")).strip(),
            str(requester.get("username", "")).strip().lstrip("@"),
        }
        for alias in requester.get("aliases", []):
            if isinstance(alias, str):
                candidates.add(alias.strip())

        return any(
            normalize_text(candidate) == normalized_target
            for candidate in candidates
            if candidate
        )

    async def _request_target_email(
        self,
        update: Update,
        request: MeetingRequest,
        *,
        chat_id: int,
        target_notice: str,
        requester_notice: Optional[str] = None,
    ) -> None:
        request.state = MeetingState.AWAITING_TARGET_EMAIL.value
        self.state_store.upsert(request)

        prompt = (
            f"{target_notice}\n\n"
            f"Trước khi tiếp tục cho cuộc họp với {request.requester_name}, "
            "hãy gửi email công việc của bạn để mình có thể thêm bạn vào Google Calendar.\n"
            "Ví dụ: ten@congty.com"
        )
        await update.get_bot().send_message(chat_id=chat_id, text=prompt)

        if requester_notice:
            await update.get_bot().send_message(
                chat_id=request.requester_id,
                text=requester_notice,
            )

    async def _resume_target_availability(
        self,
        update: Update,
        request: MeetingRequest,
        *,
        chat_id: int,
        target_notice: str,
        requester_notice: Optional[str] = None,
    ) -> None:
        request.state = MeetingState.AWAITING_TARGET_REPLY.value
        self.state_store.upsert(request)

        if requester_notice:
            await update.get_bot().send_message(
                chat_id=request.requester_id,
                text=requester_notice,
            )

        await update.get_bot().send_message(chat_id=chat_id, text=target_notice)
        await self._send_target_prompt(update, request, chat_id=chat_id)

    async def _finalize_scheduled_meeting(
        self,
        update: Update,
        request: MeetingRequest,
    ) -> None:
        try:
            event = self.calendar.create_meeting_event(
                summary=f"MyVina Demo: {request.requester_name} + {request.target_name}",
                start_time_iso=request.proposed_time_iso,
                attendee_emails=_collect_attendee_emails(self.users, request),
                participants=[request.requester_name, request.target_name],
            )
            event_link = _extract_event_link(event)
        except Exception as exc:
            logger.exception("Calendar creation failed")
            await update.message.reply_text(
                f"Đã xác nhận cuộc họp, nhưng chưa tạo được Google Calendar: {exc}"
            )
            return

        request.state = MeetingState.SCHEDULED.value
        self.state_store.upsert(request)
        summary = (
            "Đã lên lịch cuộc họp.\n"
            f"Thời gian: {_format_time(request.proposed_time_iso)}\n"
            f"Người tham gia: {request.requester_name}, {request.target_name}\n"
            f"Lịch: {event_link}"
        )
        await update.message.reply_text(summary)
        if request.target_id is not None:
            await update.get_bot().send_message(chat_id=request.target_id, text=summary)

    async def _handle_invite_start(
        self, update: Update, invite_token: str
    ) -> None:
        invite = self.state_store.get_pending_invite_by_token(invite_token)
        if invite is None:
            await update.message.reply_text("Link kết nối này không hợp lệ hoặc đã bị xoá.")
            return

        if invite.status == "cancelled":
            await update.message.reply_text("Lời mời này đã bị huỷ.")
            return

        if self._invite_is_expired(invite):
            invite.status = "expired"
            self.state_store.upsert_pending_invite(invite)
            await update.message.reply_text("Link kết nối này đã hết hạn. Hãy yêu cầu một link mới.")
            return

        request = self.state_store.get(invite.meeting_request_id)
        if request is None or request.state == MeetingState.CANCELLED.value:
            invite.status = "cancelled"
            self.state_store.upsert_pending_invite(invite)
            await update.message.reply_text("Yêu cầu cuộc họp này không còn hiệu lực.")
            return

        telegram_user = update.effective_user
        if telegram_user is None:
            raise RuntimeError("Missing effective user for invite claim.")

        if invite.status == "claimed":
            if invite.claimed_by_telegram_id != telegram_user.id:
                await update.message.reply_text("Link kết nối này đã được sử dụng.")
                return

            connected_target = self.directory_store.connect_telegram_user(
                invite.target_key,
                telegram_id=telegram_user.id,
                display_name=self._telegram_display_name(update),
                username=str(telegram_user.username or "").strip(),
            )
            self._refresh_users()
            request.target_id = telegram_user.id
            request.target_name = connected_target.get("display_name", request.target_name)
            if self._get_user_email(request.target_key):
                await self._resume_target_availability(
                    update,
                    request,
                    chat_id=telegram_user.id,
                    target_notice="Bạn đã kết nối với lời mời này rồi. Mình gửi lại câu hỏi nhé.",
                )
            else:
                await self._request_target_email(
                    update,
                    request,
                    chat_id=telegram_user.id,
                    target_notice="Bạn đã kết nối với lời mời này rồi.",
                )
            return

        connected_target = self.directory_store.connect_telegram_user(
            invite.target_key,
            telegram_id=telegram_user.id,
            display_name=self._telegram_display_name(update),
            username=str(telegram_user.username or "").strip(),
        )
        self._refresh_users()

        invite.status = "claimed"
        invite.claimed_by_telegram_id = telegram_user.id
        self.state_store.upsert_pending_invite(invite)

        request.target_id = telegram_user.id
        request.target_name = connected_target.get("display_name", request.target_name)
        if self._get_user_email(request.target_key):
            await self._resume_target_availability(
                update,
                request,
                chat_id=telegram_user.id,
                target_notice=(
                    f"Bạn đã kết nối với yêu cầu từ {request.requester_name}. "
                    "Mình sẽ hỏi bạn ngay bây giờ."
                ),
                requester_notice=(
                    f"{request.target_name} đã kết nối MyVina. "
                    "Mình đang hỏi người đó ngay bây giờ."
                ),
            )
        else:
            await self._request_target_email(
                update,
                request,
                chat_id=telegram_user.id,
                target_notice=f"Bạn đã kết nối với yêu cầu từ {request.requester_name}.",
                requester_notice=(
                    f"{request.target_name} đã kết nối MyVina. "
                    "Mình đang xin email công việc rồi sẽ hỏi lịch ngay sau đó."
                ),
            )

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        payload = context.args[0].strip() if context.args else ""
        if payload.startswith("invite_"):
            await self._handle_invite_start(update, payload)
            return

        user = self._ensure_sender_connected(update)
        await update.message.reply_text(
            "Bot demo MyVina đã sẵn sàng.\n"
            f"Bạn đang được kết nối với hồ sơ: {user.get('display_name', 'Unknown')}.\n"
            "Hãy gửi text hoặc voice, ví dụ: 'Hỏi Đức Minh có thể họp lúc 5pm ngày mai không?'\n"
            "Dùng /reset để xoá tiến trình demo đang chạy."
        )

    async def reset(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        _ = context
        user_id = update.effective_user.id
        cancelled = self.state_store.cancel_active_for_requester(user_id)
        cancelled += self.state_store.cancel_active_for_target(user_id)
        await update.message.reply_text(f"Đã reset. Đã huỷ {cancelled} yêu cầu đang hoạt động.")

    async def handle_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        _ = context
        text = (update.message.text or "").strip()
        await self._route_message(update, text)

    async def handle_voice(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        transcript = await self._transcribe_voice(update, context)
        if not transcript:
            await update.message.reply_text(
                "Mình đã nhận voice nhưng chưa thể chuyển giọng nói thành văn bản. "
                "Hãy cấu hình `ELEVENLABS_API_KEY` cho batch STT hoặc bật đường dự phòng OpenRouter."
            )
            return
        logger.info(
            "Voice transcribed via %s (language=%s, probability=%s)",
            transcript.provider,
            transcript.language_code or "unknown",
            transcript.language_probability if transcript.language_probability is not None else "n/a",
        )
        await update.message.reply_text(f"Mình nghe được: {transcript.text}")
        await self._route_message(update, transcript.text)

    async def _transcribe_voice(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> Optional[VoiceTranscript]:
        if not self.has_voice_transcriber:
            return None
        self._refresh_users()

        voice = update.message.voice
        if not voice:
            return None

        telegram_file = await context.bot.get_file(voice.file_id)

        with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as temp_file:
            temp_path = Path(temp_file.name)
        try:
            await telegram_file.download_to_drive(custom_path=str(temp_path))
            return await asyncio.to_thread(
                transcribe_voice_file,
                temp_path,
                self.settings,
                self.transcription_keyterms,
            )
        finally:
            temp_path.unlink(missing_ok=True)

    async def _route_message(self, update: Update, text: str) -> None:
        user = self._ensure_sender_connected(update)
        user_id = update.effective_user.id
        available_contacts = self._contacts_for_requester(user["key"])

        requester_flow = self.state_store.find_active_for_requester(user_id)
        target_flow = self.state_store.find_active_for_target(user_id)

        if target_flow and target_flow.state == MeetingState.AWAITING_TARGET_EMAIL.value:
            await self._handle_target_email_capture(update, target_flow, text)
            return

        if requester_flow and requester_flow.state == MeetingState.AWAITING_REQUESTER_EMAIL.value:
            await self._handle_requester_email_capture(update, requester_flow, text)
            return

        parsed_new_request = parse_command(
            text, timezone=self.settings.timezone, contacts=available_contacts
        )
        if (
            parsed_new_request.intent == "ask_availability"
            and (parsed_new_request.target_key or parsed_new_request.target_person)
            and parsed_new_request.normalized_time
            and not parsed_new_request.needs_confirmation
        ):
            # New request text should restart requester flow and ignore stale pending items.
            self.state_store.cancel_active_for_requester(user_id)
            await self._create_new_request(update, user, parsed_new_request)
            return

        if requester_flow and requester_flow.state == MeetingState.AWAITING_REQUESTER_CONFIRMATION.value:
            await self._handle_requester_initial_confirmation(update, requester_flow, text)
            return

        if target_flow and target_flow.state == MeetingState.AWAITING_TARGET_REPLY.value:
            await self._handle_target_reply(update, target_flow, text)
            return

        if requester_flow and requester_flow.state == MeetingState.AWAITING_FINAL_CONFIRMATION.value:
            await self._handle_requester_final_confirmation(update, requester_flow, text)
            return

        if requester_flow and requester_flow.state == MeetingState.AWAITING_TARGET_CONNECT.value:
            invite = self.state_store.get_pending_invite_for_request(requester_flow.id)
            if invite and invite.status == "pending" and not self._invite_is_expired(invite):
                invite_link = await self._build_invite_link(update, invite.invite_token)
                await update.message.reply_text(
                    f"{requester_flow.target_name} chưa kết nối MyVina. Hãy gửi link này:\n{invite_link}"
                )
                return

        if parsed_new_request.intent == "ask_availability":
            await update.message.reply_text(_build_command_clarification(parsed_new_request))
            return

        await update.message.reply_text(
            "Mình chưa hiểu đúng lệnh demo được hỗ trợ. Hãy thử: "
            "'Hỏi Đức Minh có họp được lúc 5pm ngày mai không?'."
        )

    async def _create_new_request(
        self,
        update: Update,
        user: dict,
        parsed: ParsedCommand,
    ) -> None:
        if self._matches_requester_identity(user, parsed.target_person):
            await update.message.reply_text(
                "Mình bỏ qua chính bạn khỏi danh sách người được hỏi. "
                "Hãy nói rõ tên người khác."
            )
            return

        target = self._resolve_target_contact(parsed)
        if not target:
            await update.message.reply_text("Người cần liên hệ chưa có trong user directory.")
            return
        if target["key"] == user["key"]:
            await update.message.reply_text(
                "Mình không nên tạo cuộc họp với chính bạn. Hãy nói rõ người khác."
            )
            return
        if not parsed.normalized_time:
            await update.message.reply_text(_build_command_clarification(parsed))
            return

        target_telegram_id = target.get("telegram_id")

        request = MeetingRequest.create(
            requester_key=user["key"],
            requester_id=update.effective_user.id,
            requester_name=user.get("display_name", "Requester"),
            target_key=target["key"],
            target_id=target_telegram_id,
            target_name=target["display_name"],
            requested_time_iso=parsed.normalized_time,
        )
        self.state_store.upsert(request)

        formatted = _format_time(parsed.normalized_time)
        target_username = str(target.get("username", "")).strip()
        target_label = request.target_name
        if target_username:
            target_label = f"{target_label} (@{target_username.lstrip('@')})"
        if target_telegram_id is None:
            action_line = "2) Tạo link kết nối một lần để người đó bấm Start rồi tiếp tục hỏi lịch"
        else:
            action_line = f"2) Hỏi lịch trống tại: {formatted}"
        await update.message.reply_text(
            "Kế hoạch trước khi MyVina thực hiện:\n"
            f"1) Liên hệ: {target_label}\n"
            f"{action_line}\n"
            "3) Quay lại xin bạn xác nhận lần cuối trước khi tạo Google Calendar\n"
            "Bạn có đồng ý thực hiện không? (yes/no)"
        )

    async def _handle_requester_initial_confirmation(
        self, update: Update, request: MeetingRequest, text: str
    ) -> None:
        answer = parse_yes_no(text)
        if answer is None:
            await update.message.reply_text("Vui lòng trả lời `yes` hoặc `no`.")
            return

        if answer is False:
            request.state = MeetingState.CANCELLED.value
            self.state_store.upsert(request)
            await update.message.reply_text("Đã huỷ.")
            return

        if request.target_id is None:
            invite = PendingInvite.create(
                meeting_request_id=request.id,
                target_key=request.target_key,
                invite_token=self._generate_invite_token(),
            )
            self.state_store.upsert_pending_invite(invite)
            request.state = MeetingState.AWAITING_TARGET_CONNECT.value
            self.state_store.upsert(request)

            invite_link = await self._build_invite_link(update, invite.invite_token)
            await update.message.reply_text(
                f"{request.target_name} chưa kết nối MyVina.\n"
                f"Hãy gửi link này cho người đó:\n{invite_link}\n"
                "Khi họ bấm Start, mình sẽ tiếp tục quy trình tự động."
            )
            return

        if not self._get_user_email(request.target_key):
            await update.message.reply_text(
                "Đã rõ. Mình sẽ xin email công việc của người được chỉ định trước rồi tiếp tục hỏi lịch."
            )
            try:
                await self._request_target_email(
                    update,
                    request,
                    chat_id=request.target_id,
                    target_notice=(
                        f"Chào {request.target_name}, MyVina đang đại diện {request.requester_name}."
                    ),
                )
            except (BadRequest, Forbidden):
                logger.exception("Failed to request target email from user %s", request.target_id)
                request.state = MeetingState.CANCELLED.value
                self.state_store.upsert(request)
                await update.message.reply_text(
                    f"Mình chưa thể nhắn cho {request.target_name}. "
                    "Hãy bảo người đó mở bot và gửi /start trước, rồi thử lại."
                )
            return

        request.state = MeetingState.AWAITING_TARGET_REPLY.value
        self.state_store.upsert(request)
        await update.message.reply_text("Đã rõ. Mình sẽ liên hệ người được chỉ định ngay bây giờ.")
        try:
            await self._send_target_prompt(update, request, chat_id=request.target_id)
        except (BadRequest, Forbidden):
            logger.exception("Failed to send message to target user %s", request.target_id)
            request.state = MeetingState.CANCELLED.value
            self.state_store.upsert(request)
            await update.message.reply_text(
                f"Mình chưa thể nhắn cho {request.target_name}. "
                "Hãy bảo người đó mở bot và gửi /start trước, rồi thử lại."
            )
            return

    async def _handle_target_email_capture(
        self,
        update: Update,
        request: MeetingRequest,
        text: str,
    ) -> None:
        email = _extract_email(text)
        if not email:
            await update.message.reply_text(
                "Mình chưa nhận ra email hợp lệ. Hãy gửi email công việc, ví dụ: ten@congty.com"
            )
            return

        self.directory_store.update_email(request.target_key, email)
        self._refresh_users()
        await self._resume_target_availability(
            update,
            request,
            chat_id=update.effective_user.id,
            target_notice="Đã lưu email công việc của bạn. Mình hỏi lịch ngay bây giờ.",
            requester_notice=(
                f"Mình đã lưu email công việc của {request.target_name}. "
                "Đang hỏi lịch ngay bây giờ."
            ),
        )

    async def _handle_target_reply(self, update: Update, request: MeetingRequest, text: str) -> None:
        action, proposed_time = parse_target_reply(
            text, timezone=self.settings.timezone, requested_time_iso=request.requested_time_iso
        )
        if action == "unknown":
            await update.message.reply_text(
                "Mình chưa hiểu rõ phản hồi. Vui lòng trả lời 'được', 'không được', "
                "hoặc đề xuất giờ khác, ví dụ: '6h30 ngày mai được'."
            )
            return

        if action == "reject":
            request.state = MeetingState.CANCELLED.value
            self.state_store.upsert(request)
            await update.message.reply_text("Đã rõ. Mình sẽ báo lại cho người yêu cầu rằng lịch hẹn đã bị từ chối.")
            await update.get_bot().send_message(
                chat_id=request.requester_id,
                text=f"{request.target_name} đã từ chối cuộc họp.",
            )
            return

        if action == "accept":
            request.proposed_time_iso = request.requested_time_iso
        elif action == "counter" and proposed_time:
            request.proposed_time_iso = proposed_time

        request.state = MeetingState.AWAITING_FINAL_CONFIRMATION.value
        self.state_store.upsert(request)

        await update.message.reply_text("Cảm ơn. Mình sẽ hỏi người yêu cầu để xác nhận lần cuối.")
        await update.get_bot().send_message(
            chat_id=request.requester_id,
            text=(
                f"{request.target_name} đã phản hồi với thời gian "
                f"{_format_time(request.proposed_time_iso)}. Bạn xác nhận chứ? (yes/no)"
            ),
        )

    async def _handle_requester_final_confirmation(
        self, update: Update, request: MeetingRequest, text: str
    ) -> None:
        answer = parse_yes_no(text)
        if answer is None:
            await update.message.reply_text("Vui lòng trả lời `yes` hoặc `no`.")
            return

        if answer is False:
            request.state = MeetingState.CANCELLED.value
            self.state_store.upsert(request)
            await update.message.reply_text("Đã huỷ.")
            await update.get_bot().send_message(
                chat_id=request.target_id,
                text=f"{request.requester_name} đã từ chối thời gian được đề xuất.",
            )
            return

        if not self._get_user_email(request.requester_key):
            request.state = MeetingState.AWAITING_REQUESTER_EMAIL.value
            self.state_store.upsert(request)
            await update.message.reply_text(
                "Trước khi tạo Google Calendar, hãy gửi email công việc của bạn.\n"
                "Ví dụ: ten@congty.com"
            )
            return

        await self._finalize_scheduled_meeting(update, request)

    async def _handle_requester_email_capture(
        self,
        update: Update,
        request: MeetingRequest,
        text: str,
    ) -> None:
        email = _extract_email(text)
        if not email:
            await update.message.reply_text(
                "Mình chưa nhận ra email hợp lệ. Hãy gửi email công việc, ví dụ: ten@congty.com"
            )
            return

        self.directory_store.update_email(request.requester_key, email)
        self._refresh_users()
        await update.message.reply_text("Đã lưu email công việc của bạn. Mình tạo Google Calendar ngay bây giờ.")
        await self._finalize_scheduled_meeting(update, request)


def _collect_attendee_emails(users: dict, request: MeetingRequest) -> list[str]:
    emails: list[str] = []
    requester = users.get(request.requester_key)
    if requester:
        requester_email = str(requester.get("email", "")).strip()
        if requester_email:
            emails.append(requester_email)
    target = users.get(request.target_key)
    if target:
        target_email = str(target.get("email", "")).strip()
        if target_email and target_email not in emails:
            emails.append(target_email)
    return emails


def _format_time(time_iso: str) -> str:
    dt = datetime.fromisoformat(time_iso)
    return dt.strftime("%Y-%m-%d %H:%M %Z")


def _extract_event_link(event: dict) -> str:
    meet_link = str(event.get("hangoutLink", "")).strip()
    if meet_link:
        return meet_link

    conference_data = event.get("conferenceData", {})
    entry_points = conference_data.get("entryPoints") or []
    for point in entry_points:
        if isinstance(point, dict):
            uri = str(point.get("uri", "")).strip()
            if uri:
                return uri

    calendar_link = str(event.get("htmlLink", "")).strip()
    return calendar_link


def _extract_email(text: str) -> str:
    match = EMAIL_PATTERN.search(text or "")
    if not match:
        return ""
    return match.group(0).strip().lower()


def _build_command_clarification(command: ParsedCommand) -> str:
    if command.reason == "ambiguous_target":
        options = ", ".join(command.candidate_target_names[:4]) or "nhiều người trùng tên"
        return (
            f"Mình thấy tên này đang trùng với nhiều người: {options}. "
            "Hãy nói rõ hơn bằng tên đầy đủ hoặc một alias riêng."
        )

    if command.reason == "confirm_intent":
        target = command.target_person or "người đó"
        time_label = _format_time(command.normalized_time) if command.normalized_time else (
            command.time_expression or "thời gian đó"
        )
        return (
            f"Mình thấy bạn nhắc tới {target} và {time_label}, "
            "nhưng chưa chắc đây là lệnh hỏi lịch rảnh. Hãy thử lại theo mẫu: "
            f"'Hỏi {target} có họp được lúc 5pm ngày mai không?'."
        )

    if command.reason == "missing_time":
        target = command.target_person or "người đó"
        return (
            f"Mình hiểu bạn muốn hỏi {target} có rảnh hay không, "
            "nhưng chưa rõ thời gian. Hãy thử lại, ví dụ: "
            f"'Hỏi {target} có họp được lúc 5pm ngày mai không?'."
        )

    if command.reason == "missing_target":
        time_label = command.normalized_time
        if time_label:
            time_label = _format_time(time_label)
        else:
            time_label = command.time_expression or "thời gian đó"
        return (
            f"Mình hiểu bạn muốn hỏi lịch trống tại {time_label}, "
            "nhưng chưa rõ người cần liên hệ."
        )

    if command.reason == "missing_target_and_time":
        return (
            "Mình hiểu đây là yêu cầu sắp lịch, nhưng còn thiếu người cần liên hệ "
            "và thời gian cụ thể."
        )

    return (
        "Mình chưa hiểu đúng lệnh demo được hỗ trợ. Hãy thử: "
        "'Hỏi Đức Minh có họp được lúc 5pm ngày mai không?'."
    )


def main() -> None:
    settings = load_settings()
    if not settings.telegram_bot_token:
        raise RuntimeError("Missing TELEGRAM_BOT_TOKEN in .env")

    bot = MyVinaDemoBot(settings)

    app = Application.builder().token(settings.telegram_bot_token).build()
    app.add_handler(CommandHandler("start", bot.start))
    app.add_handler(CommandHandler("reset", bot.reset))
    app.add_handler(MessageHandler(filters.VOICE, bot.handle_voice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, bot.handle_text))

    logger.info("MyVina demo bot started.")
    app.run_polling()


if __name__ == "__main__":
    main()
