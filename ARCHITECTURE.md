# Architecture Record · Day 24 · Trịnh Hưng Thịnh

## 1. System overview

`day24 run` đọc input → coordinator trong `solve_case` → specialist nhận một nhiệm vụ hữu hạn → MCP evidence → handoff → coordinator áp policy → verifier thuần → output. CLI kiểm schema, ghi output và trace, rồi ghi số đo. Chỉ MCP đọc dữ liệu nghiệp vụ. Không dùng LLM; lời khách không quyết định số tiền hoặc facts.

## 2. Agent ownership

| Actor | Input | Tool được gọi | Output/handoff |
|---|---|---|---|
| Coordinator | case_id, referenced_order_ids, received_at | Không | Chọn nhánh, ghép output; không lấy id từ lời khách |
| Order/item | order_id đã tham chiếu | get_order, get_order_items | Trạng thái, item, seller, price, freight, shipping deadline |
| Payment | cùng order_id | get_payments | Captures, authorization và tổng tiền |
| Shipment | cùng order_id khi cần kiểm giao hàng | get_shipment | Carrier, delivered_at, handoff timestamp |
| Refund | cùng order_id | get_refunds | Pending/failed, amount, expected_by |
| Policy | topic theo bằng chứng | get_policy | Rule cho refund, payments, SLA, delivery, data_sources |
| Verifier | output dự thảo, evidence của case, input | Không | PASS hoặc hạ xuống insufficient_evidence |

Đây là các vai trò logic chạy trong một coroutine, không phải các tiến trình hay LLM tự trị. Không cần gọi product/customer/seller profile vì không ảnh hưởng các quy tắc hiện có; seller_id lấy từ item.

## 3. Giao tiếp giữa các agent

Envelope công việc gồm case_id, tool_name và args; kết quả có evidence_ref, domain, data. Mỗi specialist emit task_assigned → tool_result_consumed → handoff EVIDENCE_READY. Handoff chỉ sau khi evidence hợp lệ được gateway trả về. Coordinator dùng refund hiện hữu trước khi đề xuất refund mới; tiếp theo đơn huỷ/hết hàng, thanh toán và giao hàng. Không có vòng lặp agent; mỗi tool/topic chỉ cần một lần trong case. Gateway timeout 60 giây/attempt, tối đa 3 attempts.

## 4. Evidence lifecycle

EvidenceGateway kiểm evidence contract trước khi trả về; ResilientGateway cache theo (case_id, tool, args). Workflow giữ evidence trong bộ nhớ cục bộ và emit tool_result_consumed cho từng ref dùng. Output chỉ trích ref đã nhận; found=false vẫn là bằng chứng vắng mặt. CLI forget_case sau finalize. Package ghép audit theo ref để xác minh nguồn gốc. Không tự tạo evidence_ref, không đọc dữ liệu hoặc audit của server trong agent.

## 5. Failure policy

| Failure | Retry | Xử lý | Trace |
|---|---|---|---|
| Timeout, 503, 429 | 3 attempts; backoff 0.5s nhân đôi, jitter 25% | GatewayError; CLI ghi fallback 0 BRL, confidence 0.2 | FALLBACK_TOOL_TRANSIENT |
| found=false | Không cần retry | insufficient_evidence, trích ref vắng mặt | ORDER_NOT_FOUND / SHIPMENT_NOT_FOUND |
| Invalid contract/request | Không retry | CLI fallback cho GatewayError | FALLBACK_TOOL_INVALID_RESPONSE / INVALID_REQUEST |
| Source conflict | Không | Hỏi data_sources; dùng shipment khi policy xác nhận; lưu data_conflicts | policy-agent consumed + handoff |
| Policy không nhận diện hoặc SLA quá hạn | Không | Hạ cấp để người kiểm tra | *_POLICY_UNSUPPORTED / REFUND_SLA_EXCEEDED |
| Invalid specialist/output | Không | Verifier hạ cấp, không sửa số liệu nguồn | VERIFICATION_FAILED |

Không sửa resilience mặc định. Ngoại lệ lập trình vẫn nổi lên để phát hiện bug; không che thành kết quả nghiệp vụ.

## 6. Verification invariants

`verification.verify_output` là hàm thuần: case_id đúng, order trong scope, mọi entity/refund-line entity có evidence, mọi ref thuộc evidence đã nhận của case, refund không âm và tổng dòng bằng tổng đề xuất (Decimal), confidence trong [0,1], no_action không có tiền, action_required có hành động. insufficient_evidence luôn 0 BRL và confidence ≤0.3. CLI kiểm output schema trước khi ghi. Confidence 0.95 cho rule khớp evidence; 0.85 khi có xung đột đã giải quyết; 0.2 khi thiếu evidence. Chưa hiệu chuẩn xác suất bằng tập độc lập.

Ngày giao trễ so theo ngày lịch; seller handoff so đầy đủ timestamp với shipping_limit_date muộn nhất. Tiền dùng Decimal và ROUND_HALF_UP ở cent. Ref và entity không dùng chéo case. Với nguồn xung đột không có policy xác nhận, không kết luận chắc chắn.

## 7. Reproducibility

Python 3.11, CPU, concurrency 1 cho CLI; không gọi model hay dịch vụ LLM. Dependency thực tế lưu ở `advanced/requirements-lock.txt` (pip freeze của môi trường kiểm thử); cài repo bằng `pip install -e ".[dev,advanced]"`. Predictions commit `ff24015` trước thí nghiệm. Fault injection và jitter không seed cố định nên số retry có thể thay đổi. Mỗi dòng runs.csv ghi workflow_sha; bổ sung verifier sau hai thí nghiệm đầu không đổi logic phân loại trên evidence hợp lệ.

Chạy `python -m pytest -q tests advanced/tests --basetemp=data/pytest-check`, `day24 simulate`, 3 lần run với server fault 0/0.05/0.2. Sau đó server mới không lỗi → `day24 run --note final` → `day24 validate` → `day24 package` → `day24 verify --mssv 2A202603907`.

Bonus nằm trong `advanced/`: review MCP server chỉ đọc outputs/traces và ghi flags riêng; AG-UI bọc solver/gateway/trace, ghi `traces/agui-trace.jsonl`, không ghi đè kết quả nộp. Local host loopback :8010, thread state trong RAM, không phải dịch vụ production có xác thực. Chi tiết lệnh và giới hạn trong `advanced/README.md`.
