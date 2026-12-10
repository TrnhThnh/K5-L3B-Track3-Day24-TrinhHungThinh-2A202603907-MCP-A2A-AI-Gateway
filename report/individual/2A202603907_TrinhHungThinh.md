# Báo cáo Day 24 · Trịnh Hùng Thịnh · 2A202603907

Fork: https://github.com/TrnhThnh/K5-L3B-Track3-Day24-TrinhHungThinh-2A202603907-MCP-A2A-AI-Gateway

## 0. Dự đoán trước thí nghiệm

Commit dự đoán: `ff24015` (đã ghi trước mọi lần chạy có note `fault=...`).
Giữ nguyên RetryPolicy: 3 attempts, exponential backoff và jitter; chạy tuần tự 100 case.
Với khoảng 600–900 logical requests, dự đoán:

| Điều kiện | retries | fallback_cases | Cơ chế |
|---|---:|---:|---|
| fault=0 | 0 | 0 | Không có lỗi tiêm; missing entity là evidence, không phải exception. |
| fault=0.05 | 30–55 | 0–1 | Retry cứu phần lớn 503; xác suất hết 3 attempts khoảng 0.05³ mỗi request. |
| fault=0.2 | 140–220 | 3–8 | Xác suất hết 3 attempts khoảng 0.2³; case nhiều request có nhiều cơ hội fallback. |

Đây là khoảng dự đoán, không phải số đo. Số thực tế và đối chiếu sẽ bổ sung sau khi chạy.


Đối chiếu: số request thực tế khi không lỗi là 497, thấp hơn khoảng giả định 600–900 vì coordinator không gọi shipment cho case thanh toán/refund và dừng ngay khi order không tồn tại. Vì vậy dự đoán retries ở fault=0.2 (140–220) cao hơn số đo 127; fallback=3 vẫn nằm trong khoảng 3–8. Ở fault=0.05 lần đầu retries=20 thấp hơn khoảng 30–55; lần lặp với verifier cuối là 30. Đây là mẫu ngẫu nhiên, chưa phải ước lượng độ tin cậy thống kê.

## 1. Thí nghiệm độ bền

Bảng lấy nguyên số từ lần gần nhất của mỗi note trong results/runs.csv; cùng workflow_sha `62681eeda213`, 100 case, RetryPolicy mặc định, chạy tuần tự CPU/local MCP. Fault là xác suất lỗi tiêm trên mỗi server attempt, không phải tỷ lệ case lỗi.

| note | workflow_sha | requests | server_calls | retries | failures | fallback_cases |
|---|---|---:|---:|---:|---:|---:|
| fault=0 | 62681eeda213 | 497 | 497 | 0 | 0 | 0 |
| fault=0.05 | 62681eeda213 | 497 | 527 | 30 | 0 | 0 |
| fault=0.2 | 62681eeda213 | 491 | 618 | 127 | 3 | 3 |
| final | 62681eeda213 | 497 | 497 | 0 | 0 | 0 |

Ở fault=0.05, 30 retry che toàn bộ lỗi (0 failure, 0 fallback); server_calls−requests=527−497=30. Ở fault=0.2, 127 retry nhưng 3 request vẫn hết 3 attempts; server_calls−requests=618−491=127. Số logical request ở fault=0.2 giảm 6 (497−491), do case dừng sớm khi nguồn bắt buộc không truy cập được. Số đo này không chứng minh có một ngưỡng lỗi cố định: chỉ có một lần chạy fault=0.2.

Ba fallback fault=0.2: L3A_MOCK_016/get_payments, L3A_MOCK_018/get_order, L3A_MOCK_082/get_policy. CLI bắt GatewayError(transient), trả insufficient_evidence, needs_investigation, confidence 0.2, 0 BRL; không dùng lời khách để bù evidence. Ref một phần của các case fallback không được CLI đưa vào output fallback mặc định.

Có 7 dòng runs.csv: 1 dev, 3 lần thí nghiệm ban đầu, 2 lần lặp fault=0.05 và fault=0, 1 final. Hai lần lặp có lý do cụ thể: sau khi thêm verifier entity/ref và guard policy, chạy lại 0/0.05 để bảng so sánh có cùng workflow_sha với fault=0.2; giữ nguyên mọi dòng cũ. Các lần cũ SHA `2b7ec59cd9a6` lần lượt có 497/497/0/0/0 (requests/server_calls/retries/failures/fallback) tại fault=0 và 497/517/20/0/0 tại fault=0.05. Không chọn bỏ kết quả bất lợi.

Final chạy trên server mới không tiêm lỗi (port 8003): 100 output, 1.791 trace event, 497 evidence ref, 0 gateway fallback. Có 9 insufficient_evidence do order không tồn tại; đây là kết luận nghiệp vụ, khác fallback do outage. Package sinh từ lệnh chính thức, không sửa tay outputs/trace/audit/CSV/ZIP. Chưa có scorer đáp án riêng nên không khẳng định accuracy hoặc điểm rubric.

## 2. Naive so với resilient

Kết quả `day24 simulate` (offline, deterministic scenarios):

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Ở transient_timeout, naive CRASH sau 2 calls; resilient OK với 3 calls và 1 retry nhờ phân loại transient và timeout có giới hạn. Ở duplicate_calls, naive 5 calls; resilient 2 calls, dedup 3 nhờ idempotency key (case_id, tool, args), cache thành công và join in-flight trong resilience.py. Ở full_outage, resilient vẫn FALLBACK sau 4 calls tổng, 2 retries; retry không tạo được evidence khi nguồn không phục hồi. Đây là số đo của mô phỏng offline, không trộn vào thí nghiệm 100 case.

## 3. Phân tích 3 case

Các ref dưới đây lấy từ output lần final nằm trong submission.zip. Agent không đọc server file. Các facts chi tiết được kiểm tra qua MCP; ảnh bonus dùng ref của phiên demo riêng nên có thể khác ref final.

### 3.1 Thiếu bằng chứng · L3A_MOCK_007

Khách nói đã trả tiền nhưng không nhận phản hồi. Order agent gọi get_order, MCP trả found=false. Không có bằng chứng capture nên không thể coi lời khách là fact. Kết luận insufficient_evidence / needs_investigation, confidence 0.2, 0 BRL và chuyển người kiểm tra. Không kết luận unsupported_claim vì không có dữ liệu để bác bỏ lời khai.

Evidence từ trace final:

| Agent | Tool | evidence_ref |
|---|---|---|
| order-agent | get_order | `ev_MOCK_vZIj2dvPW9JxqwbaPDHErJbJ5yS5d6dk` |

### 3.2 Xung đột nguồn · L3A_MOCK_021

Khách nói trễ 22 ngày. Order ghi giao 2018-01-08 17:35:24, shipment ghi 2018-01-09 19:35:24. Policy data_sources xác nhận carrier tracking có thẩm quyền, nên chọn shipment và ghi data_conflicts field delivered_at. So ngày 2018-01-09 với hẹn 2017-12-18: 22 ngày trễ. Bàn giao 2017-11-29 18:59:01 trước deadline item 2017-12-04 03:31:44, do đó late_delivery_logistics, trách nhiệm carrier_loggi; policy late_delivery hoàn phí vận chuyển 14.10 BRL. Confidence 0.85 phản ánh đã có xung đột nguồn, không phải xác suất đã hiệu chuẩn.

Evidence từ trace final:

| Agent | Tool | evidence_ref |
|---|---|---|
| order-agent | get_order | `ev_MOCK_EJM8KUjI_zq7EIA5RrWjnGIqQl6jG8sr` |
| order-agent | get_order_items | `ev_MOCK_M6nqklZ7_3mUnPNJtyvlQ1xurVWTQine` |
| payment-agent | get_payments | `ev_MOCK__o3q_SOq-i1PeoXdEL5XqJ3OJerVwKsd` |
| refund-agent | get_refunds | `ev_MOCK_RYK3PCg7Jsq9CXb0_u7IV6SfHP9IxrJS` |
| shipment-agent | get_shipment | `ev_MOCK_YkQrrHDYXGRqxsPO25YyzJjIPGWy50ri` |
| policy-agent | get_policy | `ev_MOCK_tKid41NcRP1BT28H5mlNGAnhnzz9ERTy` |
| policy-agent | get_policy | `ev_MOCK_TD_1onQzzCiAiGcvIgbQt77pjiCGzQ0D` |

### 3.3 Case còn chưa chắc khi triển khai thật · L3A_MOCK_004

Khách nói đơn đã huỷ nhưng chưa nhận refund. Refund evidence có rf_ae86a1be1a1e77d0, amount 276.48, requested_at 2017-09-17 20:50:12, expected_by 2017-10-02 20:50:12, status pending. Case nhận 2017-09-24, vẫn trong SLA 15 ngày. Vì policy không tạo refund mới khi còn trong hạn, kết luận refund_pending, no_action về tiền mới, 0 BRL, hành động thông báo chờ SLA; confidence 0.95. Điểm chưa chắc: pending không chứng minh khách thực sự sẽ nhận tiền vào hạn, và nhánh no_action là cách diễn giải trạng thái xử lý hiện tại. Chưa có scorer để xác nhận cách diễn giải này khớp đáp án. Nếu quá expected_by, code hạ cấp REFUND_SLA_EXCEEDED thay vì đoán refund_failed; triển khai thật cần evidence settlement/reconciliation và policy quá SLA riêng.

Evidence từ trace final:

| Agent | Tool | evidence_ref |
|---|---|---|
| order-agent | get_order | `ev_MOCK_CkUg5sqCxxOZrpaLcTWGSGYgxPuF3BTJ` |
| order-agent | get_order_items | `ev_MOCK_1ryYydLwz4nSmowMimhqB_DwPL6w74Ba` |
| payment-agent | get_payments | `ev_MOCK_AxoZv2B7yJnH0Al3QnwlKTx4fIVqz-yW` |
| refund-agent | get_refunds | `ev_MOCK_6ZAHBdU86iDGSJpYqwjsJ94B5JusKaUV` |
| policy-agent | get_policy | `ev_MOCK_lgBTAFMjhb5KV_KLBy4sPRAR9IleP4ZR` |

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cụ thể |
|---|---|
| Dữ liệu Olist 2016–2018, có tình huống được tiêm thêm | Refund/duplicate/source-conflict là dữ liệu sinh; số tiền và trách nhiệm đúng rule của bài không chứng minh chính sách phù hợp sàn đang vận hành. |
| Khiếu nại sinh từ mẫu câu tiếng Anh | Chưa kiểm tra hội thoại nhiều ngôn ngữ hoặc nhiều đơn; workflow hạ cấp khi không có đúng 1 referenced order, cần khảo sát thêm trên dữ liệu độc lập. |
| Gateway local, lỗi tiêm ngẫu nhiên | Retry ở 5% và 20% không mô hình hoá outage kéo dài, lỗi tương quan hoặc tải đồng thời; kết quả không suy ra uptime production. |
| Scorer so với đáp án có sẵn | Validate/verify chỉ chứng minh schema, provenance và artifacts; chưa có điểm scorer nên không suy ra accuracy thực tế hay tỷ lệ hoàn tiền đúng. |

Confidence 0.95/0.85/0.2 là mức quy ước theo rule, chưa hiệu chuẩn. Policy là văn bản đã biết; guard bảo thủ hạ cấp nếu nội dung policy thay đổi. Một câu trả lời chỉ có primary issue; tình huống nhiều vấn đề cần thiết kế tổng hợp riêng. UTC/naive timestamps của bộ dữ liệu được xử lý theo quy ước bài, chưa triển khai timezone địa phương cho sàn đa quốc gia.

## 5. Ghi nhận hỗ trợ

Codex hỗ trợ đọc đề, triển khai workflow và verifier, hai bonus, kiểm thử, chạy thí nghiệm và tổng hợp báo cáo từ số đo thực tế. Tài liệu đã đọc: README, RULES, RUBRIC, GUIDE, resilience, mock-server, hai đề nâng cao; API MCP Apps và AG-UI được kiểm tra từ SDK cài trong môi trường. Không trao đổi với người khác trong phiên này. Người học cần tự đọc, hiểu và giải thích code; tuân thủ thông báo dùng AI của Key Coach.

## 6. Bonus

Cả hai bonus ở `advanced/`, hướng dẫn chạy trong [README](../../advanced/README.md).

MCP Apps: review_case structuredContent có assessment, tài chính, trách nhiệm, conflicts, timeline và evidence-agent mapping; UI resource MIME đúng; flag_case app-only, validate case_id/reason_code, idempotent và ghi journal riêng. Local host hỗ trợ protocol bằng sandbox iframe và MCP Client in-process. Demo duyệt 007, 001, 021 rồi đánh dấu 021/MANUAL_REVIEW. Test có orphan evidence và path traversal.

![MCP Apps: đánh giá case có source conflict](../../advanced/screenshots/mcp-review.png)

AG-UI: RunAgentInput → SSE SDK, quan sát tool/step/trace, StateSnapshot/Delta, chat theo thread chỉ từ output; lỗi thành terminal RUN_ERROR và đóng tab cancel task. Demo case 021 trên server fault=0.05, policy tool có retries=1 và run hoàn tất; chat trả lời trách nhiệm carrier_loggi và 14.10 BRL. Test thứ tự tool/message/step, state cuối, follow-up không gọi MCP, và solver exception.

![AG-UI: timeline retry và chat](../../advanced/screenshots/agui-timeline-chat.png)

Kiểm thử: 65 test gốc và 15 test bổ sung; lint cho source thay đổi và advanced. Ảnh lấy từ Chrome thật qua Playwright, không dựng mock ảnh. Host local chỉ demo, chưa thử ext-apps basic-host ngoài repo; state chat trong RAM và flag lock một process, không tuyên bố sẵn sàng production. Các process demo không thay đổi outputs/traces nộp bài.
