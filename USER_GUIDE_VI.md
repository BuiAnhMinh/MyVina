# Hướng Dẫn Sử Dụng MyVina Demo Bot

## 1. Mục đích hệ thống

MyVina Demo Bot là bot Telegram hỗ trợ đặt lịch họp nội bộ theo luồng sau:

1. Người yêu cầu gửi tin nhắn text hoặc voice.
2. Bot nhận diện người cần liên hệ và thời gian mong muốn.
3. Bot xin xác nhận từ người yêu cầu trước khi hành động.
4. Bot liên hệ người được mời để hỏi có rảnh hay không.
5. Người được mời có thể đồng ý, từ chối hoặc đề xuất giờ khác.
6. Bot quay lại xin xác nhận cuối cùng từ người yêu cầu.
7. Bot tạo sự kiện Google Calendar và gửi link cuộc họp.

Hệ thống được thiết kế cho demo nhanh, tập trung vào một nghiệp vụ chính: hỏi lịch rảnh và tạo lịch họp 1-1.

## 2. Kiến trúc hệ thống

### 2.1. Các thành phần chính

Hệ thống hiện tại gồm 6 khối chính:

1. `bot.py`
   Điều phối toàn bộ workflow Telegram, xử lý `/start`, `/reset`, tin nhắn text, voice, deep link mời kết nối và các bước xác nhận.

2. `parser.py`
   Phân tích câu lệnh tự nhiên để tìm:
   - người cần liên hệ
   - thời gian họp
   - ý định hỏi lịch
   - phản hồi yes/no hoặc đề xuất giờ mới

3. `transcription.py`
   Chuyển voice note thành text.
   - Ưu tiên ElevenLabs Speech-to-Text
   - Dự phòng bằng OpenRouter nếu có cấu hình

4. `directory.py`
   Quản lý danh bạ người dùng trong SQLite.
   - lưu hồ sơ người dùng
   - alias
   - Telegram ID
   - email công việc
   - placeholder user khi chưa có trong hệ thống

5. `state.py`
   Quản lý trạng thái workflow cuộc họp trong SQLite.
   - meeting request
   - pending invite
   - trạng thái chờ xác nhận
   - huỷ hoặc hoàn tất

6. `calendar_service.py`
   Tạo Google Calendar event, thêm attendee email và sinh Google Meet link.

### 2.2. Sơ đồ luồng tổng quan

```text
Nguoi dung Telegram
   |
   v
MyVina Bot (bot.py)
   |
   +--> Voice -> transcription.py -> text
   |
   +--> parser.py -> target + time + intent
   |
   +--> directory.py -> tim/tao nguoi dung
   |
   +--> state.py -> luu trang thai workflow
   |
   +--> calendar_service.py -> tao Google Calendar event
   |
   v
Phan hoi cho requester va target
```

### 2.3. Lưu trữ dữ liệu

Hệ thống dùng chung một file SQLite, mặc định là `myvina.sqlite3`.

Các bảng chính:

1. `users`
   Hồ sơ người dùng: tên hiển thị, username, Telegram ID, email, trạng thái.

2. `user_aliases`
   Danh sách alias giúp parser nhận diện cùng một người qua nhiều cách gọi.

3. `meeting_requests`
   Bản ghi workflow của từng yêu cầu đặt lịch.

4. `pending_invites`
   Link mời một lần dùng để người chưa kết nối bot bấm `/start <invite_token>`.

`demo_users.json` chỉ là nguồn seed ban đầu, không phải nguồn dữ liệu chạy thật.

## 3. Logic nghiệp vụ chính

### 3.1. Luồng tạo lịch từ phía người yêu cầu

Người yêu cầu có thể gửi:

- text, ví dụ: `Hỏi Đức Minh có họp được lúc 5pm ngày mai không?`
- voice note với nội dung tương tự

Bot sẽ làm các bước:

1. Tự động gắn Telegram user hiện tại với một hồ sơ trong directory.
2. Nếu là voice, bot tải file về rồi chuyển giọng nói thành text.
3. Parser tìm:
   - người được hỏi
   - thời gian
   - ý định hỏi lịch
4. Nếu thiếu thông tin hoặc tên bị mơ hồ, bot yêu cầu người dùng nói rõ hơn.
5. Nếu đủ dữ liệu, bot tạo một `meeting_request` ở trạng thái chờ xác nhận ban đầu.
6. Bot trình bày kế hoạch thực hiện và hỏi `yes/no`.

### 3.2. Nếu người được mời chưa kết nối bot

Nếu target chưa có `telegram_id`, hệ thống không thể nhắn trực tiếp.

Lúc này bot sẽ:

1. Tạo `pending_invite`
2. Sinh deep link dạng `https://t.me/<bot_username>?start=invite_xxx`
3. Gửi link cho người yêu cầu để chuyển tiếp cho target
4. Chờ target bấm Start để claim lời mời

Sau khi target kết nối thành công:

1. Bot cập nhật `telegram_id` cho target
2. Tiếp tục workflow đang dở
3. Nếu target chưa có email công việc, bot hỏi email trước
4. Sau đó bot mới hỏi lịch rảnh

### 3.3. Nếu người được mời chưa có trong directory

Nếu parser đọc được tên nhưng không match được user hiện có, hệ thống sẽ:

1. Tạo placeholder user trong SQLite
2. Gắn trạng thái `unknown`
3. Sinh invite link như trường hợp chưa kết nối

Điều này giúp demo không phụ thuộc hoàn toàn vào danh bạ seed sẵn.

### 3.4. Luồng phản hồi của người được mời

Khi target đã kết nối, bot hỏi theo kiểu hội thoại tự nhiên:

- `được`
- `không được`
- `6h30 ngày mai được`

Bot phân loại phản hồi thành 4 nhóm:

1. `accept`
   Đồng ý đúng khung giờ ban đầu

2. `reject`
   Từ chối cuộc họp

3. `counter`
   Đề xuất thời gian mới

4. `unknown`
   Không hiểu rõ phản hồi, bot sẽ yêu cầu trả lời lại

Sau khi target phản hồi hợp lệ, bot quay về hỏi requester để xác nhận lần cuối.

### 3.5. Luồng xác nhận cuối và tạo lịch

Nếu requester đồng ý:

1. Bot kiểm tra email công việc của requester
2. Nếu thiếu email, bot hỏi bổ sung
3. Bot gọi Google Calendar API để tạo event 30 phút
4. Bot thêm email của requester và target vào attendee list
5. Bot cố gắng tạo Google Meet link
6. Bot gửi tóm tắt cuộc họp cho cả hai bên

Nếu requester từ chối ở bước cuối:

1. Workflow bị chuyển sang `CANCELLED`
2. Target sẽ nhận được thông báo rằng đề xuất thời gian đã bị từ chối

## 4. State machine của workflow

Các trạng thái chính trong `MeetingState`:

1. `AWAITING_REQUESTER_CONFIRMATION`
   Đã parse xong yêu cầu mới, chờ requester nói `yes/no`.

2. `AWAITING_TARGET_CONNECT`
   Target chưa kết nối bot, đang chờ họ bấm deep link.

3. `AWAITING_TARGET_EMAIL`
   Đã kết nối được target nhưng thiếu email công việc.

4. `AWAITING_TARGET_REPLY`
   Đã đủ điều kiện để hỏi target về lịch trống.

5. `AWAITING_FINAL_CONFIRMATION`
   Target đã phản hồi, chờ requester xác nhận lần cuối.

6. `AWAITING_REQUESTER_EMAIL`
   Cần email công việc của requester trước khi tạo lịch.

7. `SCHEDULED`
   Đã tạo lịch thành công.

8. `CANCELLED`
   Yêu cầu bị huỷ hoặc từ chối.

Luồng chuẩn:

```text
AWAITING_REQUESTER_CONFIRMATION
   -> AWAITING_TARGET_CONNECT        (neu target chua ket noi)
   -> AWAITING_TARGET_EMAIL          (neu target thieu email)
   -> AWAITING_TARGET_REPLY          (neu target da san sang)
   -> AWAITING_FINAL_CONFIRMATION
   -> AWAITING_REQUESTER_EMAIL       (neu requester thieu email)
   -> SCHEDULED
```

Các nhánh huỷ có thể xảy ra ở nhiều điểm và đều đi về `CANCELLED`.

## 5. Cách parser hiểu câu lệnh

### 5.1. Nhận diện người cần liên hệ

Parser ưu tiên các nguồn sau:

1. `@username`
2. `display_name`
3. alias trong SQLite
4. tên trích trực tiếp từ câu tự nhiên

Nếu tên trùng nhiều người, bot sẽ không tự chọn mà yêu cầu người dùng nói rõ hơn.

### 5.2. Nhận diện thời gian

Parser hỗ trợ cả tiếng Việt và tiếng Anh, ví dụ:

- `5pm tomorrow`
- `17h`
- `6h30 ngay mai`
- `thu 6 luc 3pm`
- `5 giờ`
- `sáu giờ rưỡi` theo dạng từ đơn giản đã được chuẩn hoá không dấu

Một số logic đáng chú ý:

1. Nếu không nêu ngày mà giờ đó đã trôi qua, bot sẽ hiểu là ngày hôm sau.
2. Với cách nói kiểu Việt như `5h`, `6h30`, hệ thống có xu hướng suy đoán là buổi chiều nếu không có chỉ dấu sáng/chiều.
3. Nếu target trả lời giờ mới nhưng không nói lại ngày, bot sẽ cố căn theo ngày đã yêu cầu trước đó.

### 5.3. Nhận diện yes/no

Bot hiểu cả tiếng Việt và tiếng Anh:

- yes: `yes`, `ok`, `sure`, `được`, `rảnh`, `có thể`
- no: `no`, `không`, `bận`, `từ chối`, `cancel`

## 6. Hướng dẫn cài đặt và cấu hình

### 6.1. Cài dependency

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 6.2. Cấu hình `.env`

Các biến quan trọng:

1. `TELEGRAM_BOT_TOKEN`
   Bắt buộc để bot chạy.

2. `TIMEZONE`
   Mặc định là `Asia/Ho_Chi_Minh`.

3. `DATABASE_PATH`
   Mặc định là `myvina.sqlite3`.

4. `ELEVENLABS_API_KEY`
   Dùng cho voice transcription theo đường chính.

5. `OPENROUTER_API_KEY`
   Dùng làm đường dự phòng nếu ElevenLabs không có hoặc lỗi.

6. `GOOGLE_CREDENTIALS_PATH`
   Mặc định là `credentials.json`.

7. `GOOGLE_TOKEN_PATH`
   Mặc định là `token.json`.

8. `GOOGLE_CALENDAR_ID`
   Mặc định là `primary`.

### 6.3. Seed danh bạ ban đầu

Nếu muốn import từ file legacy:

```bash
python seed_directory.py demo_users.json
```

### 6.4. Chạy bot

```bash
python bot.py
```

## 7. Cách sử dụng theo vai trò

### 7.1. Người yêu cầu cuộc họp

1. Mở bot và gửi `/start`
2. Gửi yêu cầu bằng text hoặc voice
3. Xác nhận kế hoạch bằng `yes`
4. Nếu bot yêu cầu, gửi email công việc
5. Xác nhận lần cuối sau khi target phản hồi

Ví dụ câu lệnh:

- `Hỏi Đức Minh có thể họp lúc 5pm ngày mai không?`
- `Check with @ducminh if he is free at 3pm Friday`

### 7.2. Người được mời họp

1. Nếu chưa kết nối bot, bấm link mời từ requester
2. Gửi `/start` qua deep link
3. Nếu bot yêu cầu, gửi email công việc
4. Trả lời tự nhiên:
   - `được`
   - `không được`
   - `6h30 ngày mai được`

### 7.3. Người vận hành demo

1. Chuẩn bị `.env`, `credentials.json`
2. Có thể seed dữ liệu từ `demo_users.json`
3. Theo dõi log khi chạy `python bot.py`
4. Dùng `/reset` để huỷ các workflow đang mở khi test

## 8. Tình huống hệ thống xử lý

### 8.1. Target chưa từng dùng bot

Hệ thống tạo invite link để requester gửi cho target.

### 8.2. Thiếu email

Hệ thống sẽ chặn bước tạo Google Calendar cho đến khi có đủ email công việc của người liên quan.

### 8.3. Tên bị mơ hồ

Nếu nhiều user có alias gần giống nhau, bot sẽ yêu cầu chỉ rõ hơn thay vì đoán.

### 8.4. Không hiểu voice hoặc text

Nếu transcription thất bại hoặc parser không đủ dữ liệu, bot sẽ yêu cầu người dùng nói lại rõ hơn.

## 9. Giới hạn hiện tại

Đây là bản demo nên hiện có các giới hạn sau:

1. Chỉ hỗ trợ một intent chính: hỏi lịch rảnh để tạo cuộc họp.
2. Chủ yếu tối ưu cho cuộc họp 1-1.
3. Chỉ hỗ trợ một vòng counter-offer.
4. Thời lượng event đang cố định là 30 phút.
5. Chưa có giao diện quản trị riêng, mọi thứ đi qua Telegram + SQLite.

## 10. Gợi ý mở rộng

Các hướng mở rộng phù hợp với kiến trúc hiện tại:

1. Hỗ trợ nhiều attendee
2. Hỗ trợ nhiều vòng thương lượng giờ
3. Kiểm tra free/busy trực tiếp trên Google Calendar trước khi hỏi target
4. Bổ sung dashboard quản lý user directory và meeting history
5. Chuẩn hoá parser bằng intent classification hoặc LLM routing

## 11. Tệp quan trọng trong dự án

- `bot.py`: điều phối bot và workflow
- `parser.py`: phân tích ngôn ngữ tự nhiên
- `directory.py`: user directory SQLite
- `state.py`: workflow state SQLite
- `transcription.py`: voice-to-text
- `calendar_service.py`: tạo Google Calendar event
- `config.py`: đọc cấu hình từ `.env`
- `seed_directory.py`: import `demo_users.json` vào SQLite

## 12. Kết luận

MyVina Demo Bot là một hệ thống điều phối lịch họp theo hướng event-driven đơn giản:

- Telegram là kênh giao tiếp
- parser chịu trách nhiệm hiểu ý định
- SQLite giữ trạng thái và danh bạ
- Google Calendar là đích cuối cùng để chốt cuộc họp

Tài liệu này có thể dùng như user guide cho demo, đồng thời cũng là tài liệu kiến trúc ở mức thực thi để giải thích hệ thống đang chạy như thế nào.
