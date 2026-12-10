# Báo cáo Day 24 · Trịnh Hùng Thịnh · 2A202603907

Fork: https://github.com/TrnhThnh/K5-L3B-Track3-Day24-TrinhHungThinh-2A202603907-MCP-A2A-AI-Gateway

## 0. Dự đoán trước thí nghiệm

Dự đoán này được commit trước mọi lần chạy có note `fault=...`.
Giữ nguyên RetryPolicy: 3 attempts, exponential backoff và jitter; chạy tuần tự 100 case.
Với khoảng 600–900 logical requests, dự đoán:

| Điều kiện | retries | fallback_cases | Cơ chế |
|---|---:|---:|---|
| fault=0 | 0 | 0 | Không có lỗi tiêm; missing entity là evidence, không phải exception. |
| fault=0.05 | 30–55 | 0–1 | Retry cứu phần lớn 503; xác suất hết 3 attempts khoảng 0.05³ mỗi request. |
| fault=0.2 | 140–220 | 3–8 | Xác suất hết 3 attempts khoảng 0.2³; case nhiều request có nhiều cơ hội fallback. |

Đây là khoảng dự đoán, không phải số đo. Số thực tế và đối chiếu sẽ bổ sung sau khi chạy.

## 5. Ghi nhận hỗ trợ

Codex hỗ trợ đọc đề, triển khai workflow, bonus, kiểm thử và tổng hợp báo cáo từ số đo thực tế.
Tài liệu: README, RULES, RUBRIC, GUIDE, resilience, mock-server và hai đề nâng cao trong repo.
Không trao đổi với người khác trong phiên thực hiện này. Người học cần tự đọc, hiểu và giải thích code.
