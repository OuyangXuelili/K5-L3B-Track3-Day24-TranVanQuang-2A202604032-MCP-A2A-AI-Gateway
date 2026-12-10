# Architecture Record · Day 24 · Track 3

## 1. System overview

`inputs/<case_id>.json` → Coordinator → Specialists → Verifier → output JSON và trace. Specialists lấy dữ liệu qua ResilientGateway → MCP Evidence Gateway. Workflow không đọc dữ liệu nội bộ server, audit hoặc đáp án. Lời khách chỉ dùng định tuyến; kết luận dựa vào evidence và policy nhận qua MCP.

Thiết kế dùng các vai trò có quyền tool riêng trong cùng tiến trình Python, chạy tuần tự bằng async. Đây là điều phối theo quy tắc, chưa phải các LLM agent độc lập hoặc A2A qua mạng. Không có chi phí gọi LLM.

## 2. Agent ownership

| Actor | Input | Quyền tool và trách nhiệm | Output/handoff |
|---|---|---|---|
| Coordinator | Case, customer, order IDs, lời khách | Chọn nhánh refund, canceled/unavailable, shipment hoặc payment; không gọi trực tiếp tool ngoài ledger | task_assigned, nhận EVIDENCE_READY |
| Order/item | order_id hoặc seller_id | get_order, get_order_items, get_seller; xác định đơn và phạm vi entity | Data và evidence_ref |
| Payment | order_id | get_payments; đối soát captured amount, authorization và số tiền đơn | Data và evidence_ref |
| Shipment | order_id | get_shipment; ngày giao, bàn giao và carrier | Data và evidence_ref |
| Refund | order_id | get_refunds; trạng thái refund, hạn xử lý | Data và evidence_ref |
| Policy | topic | get_policy; refund, refund_sla, payments, late_delivery, data_sources | Policy và evidence_ref |
| Verifier | Output dự kiến, ledger riêng của case | Không gọi tool; kiểm schema và invariant trước finalize | PASS hoặc DOWNGRADE, OUTPUT_VERIFIED |

Allowlist được thực thi trong `Investigation.collect`; gọi sai quyền gây lỗi. Các vai trò không trao đổi prompt hay suy luận riêng.

## 3. Giao tiếp giữa các agent

Coordinator giao một tool và tham số trong phạm vi case. Trace có `case_id`, actor, target, tool_name, decision_code và evidence_refs theo contract. Sau khi MCP trả về, specialist emit `tool_result_consumed`, sau đó `handoff` về coordinator. Verifier nhận task CHECK_INVARIANTS và trả OUTPUT_VERIFIED. Ledger được khởi tạo mới cho mỗi solve_case.

Không có vòng lặp agent tự gọi nhau. Mỗi nhánh gọi số tool hữu hạn; gateway giới hạn retry, timeout và dedup. Không chạy song song các case trong workflow. CLI chịu trách nhiệm fallback khi tool lỗi; trace lưu sự kiện và mã quyết định quan sát được.

## 4. Evidence lifecycle

Gateway validate evidence envelope và lấy ref do server cấp. `collect` lưu toàn bộ envelope vào ledger, trả data cho specialist và ghi sự kiện tiêu thụ ref. Output dùng các ref đã thu thập của cùng lượt điều tra; không tạo hoặc sao chép ref. Verifier kiểm các ref thuộc ledger và schema trước trả kết quả.

Entity lấy từ dữ liệu đơn, items, payments, shipment và refunds. Lời khách không chứng minh việc thanh toán hay giao trễ. Đơn không tồn tại hoặc khác customer dẫn đến insufficient_evidence. Nếu ngày giao trong order khác shipment, lấy policy data_sources, ghi data_conflicts và ưu tiên shipment khi policy cho phép. Mỗi quyết định policy được liên kết với ledger qua trace; output giữ toàn bộ evidence_refs của quyết định.

## 5. Failure policy

| Failure | Retry? | Fallback hoặc xử lý | Trace/code |
|---|---|---|---|
| Timeout, 5xx, 429 | Tối đa 3 attempts; backoff base 0.5s, cap 8s, jitter 0.25; timeout 60s | Hết retry thì CLI trả insufficient_evidence, không đề nghị hoàn khi thiếu dữ liệu | FALLBACK_TOOL_TRANSIENT |
| Not found | Không; negative cache | Không suy đoán entity, trả thiếu bằng chứng | FALLBACK_TOOL_NOT_FOUND hoặc MISSING_ORDER |
| Evidence envelope sai | Không | Không tiêu thụ dữ liệu lỗi; fallback | FALLBACK_TOOL_INVALID_RESPONSE |
| Source conflict | Không cần gọi lại cùng nguồn | Lấy policy data_sources; ghi nguồn được chọn, giảm confidence; thiếu policy thì hạ kết luận | CARRIER_TRACKING_AUTHORITATIVE |
| Specialist result vi phạm invariant | Không | Hạ về insufficient_evidence | verification_completed: DOWNGRADE |
| LLM lỗi | Workflow không dùng LLM | Bộ simulate của template kiểm failover/circuit breaker/rule fallback riêng | provider trong kết quả simulate |

Không thay đổi resilience.py. Retry chỉ áp dụng lỗi transient, không che lỗi contract. Test offline bằng `day24 simulate`; số đo thật từ `day24 run`.

## 6. Verification invariants

- Output đúng schema, đúng case; evidence_refs có trong ledger hiện tại.
- Tổng refund_lines bằng recommended_refund_brl; dùng Decimal và làm tròn 2 chữ số trước tính.
- no_action có tổng refund bằng 0; insufficient_evidence không hoàn tiền và confidence không quá 0.4; mọi confidence nằm trong [0,1].
- Affected entity IDs phải xuất hiện trong dữ liệu đã nhận. Kiểm hiện tại dùng tìm chuỗi trong ledger; chưa thay thế được xác minh quan hệ entity bằng kiểu dữ liệu chặt chẽ.
- Duplicate capture cần authorization_id và amount trùng; nhiều payment hợp lệ có tổng đúng không bị kết luận là charge trùng.
- Giao trễ so theo ngày lịch; trách nhiệm seller so đầy đủ timestamp bàn giao với shipping_limit_date muộn nhất. Logistics chịu trách nhiệm khi seller bàn giao trong hạn.
- Refund complaint được xét trước trạng thái canceled để phân biệt refund_failed với một yêu cầu hoàn tiền mới. Action và party được tạo trong cùng nhánh quyết định; verifier chưa có ma trận độc lập cho mọi tổ hợp action/party.

## 7. Reproducibility

Đã chạy Python 3.13 trên Windows, cài `pip install -e ".[dev,advanced]"`. Phiên bản thực tế ở `advanced/requirements-tested.txt`. Không cần GPU, Docker hoặc LLM key. MCP key riêng nằm trong .env, không đưa vào Git. World tạo từ Olist có 91 orders và 100 cases, fingerprint khớp data-v2 của khóa học; validate-inputs đã PASS. Dataset release có SHA256 `4cc6a3072af3b3861f39dc15b097fc62b4fe7d33c31b3f5a14f904fa545843cd`.

Thí nghiệm dùng cổng 8024 (fault=0), 8025 (0.05), 8026 (0.2). CLI không cung cấp seed cho lần chạy lỗi nên retry có thể khác khi chạy lại. Mỗi điều kiện chạy một lần trên 100 cases; chưa đủ để ước lượng tail risk hoặc latency phân vị. Các run dev vẫn giữ trong CSV để giải thích sửa routing, không xóa lịch sử.

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\day24.exe mock-server --port 8024
# Terminal khác, sau khi server đã khởi động lại không tiêm lỗi:
.venv\Scripts\day24.exe run --note final
.venv\Scripts\day24.exe package
.venv\Scripts\day24.exe verify --mssv 2A202604032
```

Bonus: MCP Apps review đọc outputs/trace đã sinh; AG-UI stream workflow thật qua SSE và giữ state theo thread. Frontend và MCP host trao đổi JSON-RPC; cờ review ghi idempotent. Xem `advanced/README.md` để chạy. Các endpoint demo chỉ dành cho localhost; state hội thoại nằm trong bộ nhớ.
