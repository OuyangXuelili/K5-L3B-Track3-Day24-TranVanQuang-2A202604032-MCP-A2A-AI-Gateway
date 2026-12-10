# Báo cáo Day 24 · Track 3 · Trần Văn Quang · 2A202604032

## 0. Dự đoán trước thí nghiệm

Dự đoán được ghi trước các lần chạy có nhãn `fault=...`. Chưa tạo commit dự đoán vì đang chờ quyền commit local; không ghi thay mã commit bằng số liệu giả.

| Điều kiện | Dự đoán retries | Dự đoán fallback_cases | Cơ chế dự kiến |
|---|---:|---:|---|
| fault=0 | 0 | 0 | Gateway không tiêm lỗi, mỗi truy vấn hợp lệ gọi server một lần. |
| fault=0.05 | 20–50 | 0–1 | Với khoảng 500–800 truy vấn, retry tối đa 3 lần thường che được lỗi rời rạc. |
| fault=0.2 | 100–200 | 2–8 | Xác suất một truy vấn lỗi đủ 3 lần khoảng 0,2³; nhiều truy vấn khiến một số case phải fallback. |

Đây là khoảng dự đoán, chưa phải kết quả đo. Mọi fallback do lỗi nguồn phải trả insufficient_evidence, không đề nghị hoàn tiền khi thiếu bằng chứng.
