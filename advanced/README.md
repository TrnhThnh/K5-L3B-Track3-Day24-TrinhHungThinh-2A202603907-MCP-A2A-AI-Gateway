# Bonus · MCP Apps + AG-UI

Chạy từ thư mục gốc repo bằng Python của `.venv`.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,advanced]"
# Terminal 1: .env đã cấu hình MCP_API_KEY, không commit key.
.\.venv\Scripts\day24.exe mock-server --fault-rate 0.05
# Terminal 2
.\.venv\Scripts\python.exe -m advanced.web
```

Mở **http://127.0.0.1:8010**. Chọn case → **Duyệt MCP App** hoặc **Điều tra trực tiếp**.
Các case trong dropdown lấy từ outputs do CLI sinh; chạy `day24 run --note dev` trước demo nếu chưa có output.

MCP Apps: host local dùng MCP Client in-process để list/call tool và đọc UI resource thật;
iframe `sandbox="allow-scripts"` thực hiện initialize/initialized, tool-input/result, tools/call
và size-changed bằng JSON-RPC postMessage. Chỉ nhận event.source đúng parent/iframe;
DOM dùng textContent. Tool flag_case có visibility app, regex reason_code và idempotency
(case_id, reason_code). Flags ghi riêng `review/flags.jsonl`; không thay đổi output nộp.

Dùng MCP server trực tiếp trong host khác: command `.venv/Scripts/python.exe`, arguments
`-m advanced.review`, cwd thư mục repo. Transport mặc định stdio.

AG-UI: `/run` nhận RunAgentInput, trả SSE chuẩn SDK. Observer bọc workflow, không đọc raw
server files. Tool result chỉ chứa evidence_ref, domain, found, retries; retries là chênh lệch
counter của ResilientGateway trong một call, hiển thị sau khi tool hoàn tất. Timeline có
STEP events và StateDelta. Chat dùng output gần nhất cùng threadId; không gọi LLM hay MCP
cho câu hỏi tiếp. Demo trace chỉ ghi `traces/agui-trace.jsonl`.

Đóng tab sẽ cancel task điều tra và đóng context kết nối MCP. Error stream kết thúc bằng
RUN_ERROR, không lộ exception text nhạy cảm. State thread nằm trong RAM, mất khi restart;
không có authentication hoặc persistence cho dịch vụ production. Flag lock chỉ đảm bảo
trong một process, vì vậy chạy một worker. Case review chỉ dùng artifact của CLI; AG-UI
không ghi đè artifacts nộp bài. Không mở cổng demo ra Internet.

## Kiểm thử

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests advanced/tests --basetemp=data/pytest-check
.\.venv\Scripts\ruff.exe check src/student_agent/workflow.py src/student_agent/verification.py advanced
```

15 test bổ sung: MCP Client in-process, metadata/resource, evidence orphan, path traversal,
flag idempotency; AG-UI order/state/chat/error/privacy; 11 nhánh nghiệp vụ và ranh giới ngày/giờ.
Test gốc không chỉnh sửa. Dùng `python -m pytest` để import package advanced từ repo root.
`requirements-lock.txt` ghi dependency thực tế của môi trường kiểm thử; Playwright chỉ dùng cho demo.

## Demo đã thực hiện

Chrome headless qua Playwright: duyệt `L3A_MOCK_007`, `001`, `021`; đánh dấu `021/MANUAL_REVIEW`.
AG-UI chạy `021` trên gateway fault=0.05, kết thúc thành công và chat về trách nhiệm, tiền hoàn.
Ảnh AG-UI có một tool policy `retries: 1`; đây là logical tool call được gateway cứu bằng retry.
Không chèn lỗi hoặc sửa output để tạo ảnh. Không có lỗi JavaScript trong phiên demo hoàn tất.

![MCP Apps](screenshots/mcp-review.png)

![AG-UI timeline và chat](screenshots/agui-timeline-chat.png)

## Câu hỏi thiết kế

Tách review server khỏi evidence server để quyền duyệt không sửa nguồn bằng chứng. Nên duyệt
thủ công khi confidence thấp, tiền lớn hoặc có source conflict; flag chỉ yêu cầu kiểm tra,
không tự phát lệnh chuyển tiền. postMessage không mang key, prompt, chain-of-thought hay
raw customer data. Tool result được rút gọn để hạn chế tiết lộ; output cuối chỉ dùng schema
kết quả. StateSnapshot dùng đầu run/reconnect, StateDelta dùng thay đổi nhỏ trong run.
Host local minh hoạ protocol; chưa kiểm tra tương thích bằng ext-apps basic-host bên ngoài.
