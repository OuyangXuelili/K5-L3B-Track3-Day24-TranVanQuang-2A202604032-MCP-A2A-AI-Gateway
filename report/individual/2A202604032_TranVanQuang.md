# Báo cáo Day 24 · Track 3 · Trần Văn Quang · 2A202604032

Lớp: L3B. Repo nguồn: https://github.com/VinUni-AI20k/K5-L3-Track3-Day24-MCP-A2A-AI-Gateway.

Fork public: https://github.com/OuyangXuelili/K5-L3B-Track3-Day24-TranVanQuang-2A202604032-MCP-A2A-AI-Gateway. Đã kiểm tra truy cập công khai không cần đăng nhập. Hồ sơ nộp gồm workflow, ARCHITECTURE, số đo thí nghiệm, ZIP kết quả, báo cáo cá nhân và code bonus. Việc nộp link trên LMS do học viên thực hiện.

## 0. Dự đoán trước thí nghiệm

Commit dự đoán: `9b904c2`, lúc 16:27:02 ngày 10/12/2026 (UTC+7), trước lần fault đầu tiên lúc 16:27:41. Nội dung dự đoán gốc giữ nguyên dưới đây.

| Điều kiện | Dự đoán retries | Dự đoán fallback_cases | Cơ chế dự kiến |
|---|---:|---:|---|
| fault=0 | 0 | 0 | Gateway không tiêm lỗi, mỗi truy vấn hợp lệ gọi server một lần. |
| fault=0.05 | 20–50 | 0–1 | Với khoảng 500–800 truy vấn, retry tối đa 3 lần thường che được lỗi rời rạc. |
| fault=0.2 | 100–200 | 2–8 | Xác suất một truy vấn lỗi đủ 3 lần khoảng 0,2³; nhiều truy vấn khiến một số case phải fallback. |

Kết quả fault=0 đúng dự đoán. Ở fault=0.05, thực tế 15 retry thấp hơn khoảng 20–50; ở fault=0.2 là 77 retry và 0 fallback, đều thấp hơn dự đoán. Lý do chính là ước lượng ban đầu 500–800 truy vấn cao hơn 370 truy vấn thực tế. Chỉ một tập lỗi ngẫu nhiên ở mỗi mức cũng có thể chưa xuất hiện chuỗi 3 lỗi liên tiếp. Với giả thiết độc lập, tại p=0.2, một truy vấn hết 3 attempts có xác suất khoảng 0.008; kỳ vọng thô khoảng 2.96 truy vấn trên 370, nhưng không đồng nghĩa bắt buộc có 3 truy vấn thất bại trong một lần chạy. Đơn vị truy vấn và case cũng khác nhau. Không chỉnh dự đoán sau khi có số đo.

## 1. Thí nghiệm độ bền

Số liệu lấy nguyên từ `results/runs.csv`. Mỗi điều kiện dùng 100 cases, cùng workflow SHA `440d621aeb43`, retry tối đa 3 attempts, timeout 60 giây; không dùng LLM.

| note | workflow_sha | requests | server_calls | retries | failures | fallback_cases |
|---|---|---:|---:|---:|---:|---:|
| fault=0 | 440d621aeb43 | 370 | 370 | 0 | 0 | 0 |
| fault=0.05 | 440d621aeb43 | 370 | 385 | 15 | 0 | 0 |
| fault=0.2 | 440d621aeb43 | 370 | 447 | 77 | 0 | 0 |

Trong ba lần chạy này, retry phục hồi được các lỗi tiêm tới fault=0.2 mà không còn failures hoặc fallback case. Chưa đo được ngưỡng fault bắt đầu fallback: kết quả 0 ở fault=0.2 không chứng minh sẽ luôn thành công ở mức này.

`requests` là truy vấn logic; `server_calls` gồm lần thử lại. Với fault=0.05, server_calls tăng 15 so với 370, tương đương 4.05%; với fault=0.2 tăng 77, tương đương 20.81%. Do đó chi phí truy vấn tăng dù cùng số case. Các tỷ lệ này là overhead retry, không phải độ chính xác nghiệp vụ hoặc xác suất lỗi server được ước lượng.

Ở fault=0.2 không có case bị gateway fallback. Chín case được kết luận insufficient_evidence là thiếu dữ liệu nghiệp vụ, không phải lỗi hạ tầng; chúng không thuộc fallback_cases. Nếu retry cạn, CLI trả insufficient_evidence để tránh đề nghị hoàn tiền không có bằng chứng.

CSV giữ đủ lịch sử: `dev` để chạy thử; `dev-routing-review` sau sửa thứ tự routing; ba dòng fault để đo; hai dòng final để đóng gói. Lượt final 16:42:42 được chạy sau khi khởi động lại gateway cổng 8024 với fault=0, nhằm đáp ứng bước kiểm tra trước nộp. Lượt này có 370 requests, 370 server_calls, 0 retry, 0 failure, 0 fallback. Output và trace trong ZIP lấy từ lượt cuối này, gồm 100 outputs và 1701 trace events. Không sửa tay kết quả sinh ra.

## 2. Naive so với resilient (`day24 simulate`)

Đây là các kịch bản offline của template, tách khỏi ba lần đo lỗi ngẫu nhiên trên gateway.

| Scenario | Naive | Calls naive | Resilient | Calls resilient | Retry | Dedup | LLM provider |
|---|---|---:|---|---:|---:|---:|---|
| happy_path | OK | 4 | OK | 4 | 0 | 0 | — |
| transient_timeout | CRASH | 2 | OK | 3 | 1 | 0 | — |
| server_503_twice | CRASH | 1 | OK | 4 | 2 | 0 | — |
| hung_call | OK | 2 | OK | 3 | 1 | 0 | — |
| full_outage | CRASH | 2 | FALLBACK | 4 | 2 | 0 | — |
| not_found | CRASH | 1 | FALLBACK | 1 | 0 | 0 | — |
| bad_response | CRASH | 2 | FALLBACK | 2 | 0 | 0 | — |
| duplicate_calls | OK | 5 | OK | 2 | 0 | 3 | — |
| llm_primary_down | CRASH | 1 | OK | 1 | 0 | 0 | secondary |
| llm_bad_json | CRASH | 1 | OK | 1 | 0 | 0 | secondary |
| llm_all_down | CRASH | 1 | FALLBACK | 1 | 0 | 0 | rule_fallback |

Trong 11 kịch bản, naive crash 8; resilient trả OK ở 7 và FALLBACK ở 4, không crash. `server_503_twice` cho thấy naive dừng ở lời gọi lỗi, còn ResilientGateway phân loại 503 là transient, đợi backoff rồi thử lại trong giới hạn. `duplicate_calls` giảm từ 5 xuống 2 server calls nhờ cache/idempotency key theo case, tool và arguments, với 3 lần dedup. Với full_outage, retry không tạo ra bằng chứng; hệ thống phải hạ kết luận thay vì tiếp tục vô hạn. Các số calls này thuộc chương trình simulate, không phải latency hay số lần gọi của một case bất kỳ trong bộ 100.

## 3. Phân tích 3 case

Các evidence_ref dưới đây lấy từ trace của lượt final cuối. Ref trong ảnh demo có thể khác vì demo gọi MCP lại, server cấp ref mới.

### 3.1 `L3A_MOCK_007`: insufficient_evidence

Khách nói đã trả tiền cho đơn `17730abfa8d9d28e57620c6e99043790` và chưa nhận phản hồi. Coordinator giao order-agent gọi get_order; nguồn trả found=false. Đây là bằng chứng về việc không tìm được đơn trong nguồn, chưa chứng minh khách chưa trả tiền.

| Agent | Tool | evidence_ref |
|---|---|---|
| order-agent | get_order | `ev_MOCK_IkqBW0zFzI8CuSVqUsWc32n8_R4bPnfs` |

Kết luận `insufficient_evidence`, confidence 0.20, needs_investigation, đề nghị hoàn 0 BRL và ESCALATE_TO_MANUAL_REVIEW. Không gán trách nhiệm cho seller hoặc logistics và không dùng mã đơn từ lời khách làm entity đã xác minh. Verifier kiểm schema, refs và tổng tiền trước finalize.

### 3.2 `L3A_MOCK_021`: xung đột ngày giao

Khách nói đơn `be8e82214fcaada34c6b645f54e20737` đến trễ 22 ngày và muốn bồi thường. Order-agent lấy đơn/items; shipment-agent lấy tracking; policy-agent lấy late_delivery và data_sources.

| Agent | Tool | evidence_ref |
|---|---|---|
| order-agent | get_order | `ev_MOCK_reUMGC2SjHU8SAoLmIIoJDBmeDPlaPV4` |
| order-agent | get_order_items | `ev_MOCK_7XPjXI1nvn8q6i96yYtEQG4LBpw8xY2n` |
| shipment-agent | get_shipment | `ev_MOCK_bYFOWhIKzeaVPyUmdokfBH2x5row9vMI` |
| policy-agent | get_policy | `ev_MOCK_TPnCOL7un9aHfFluXLN7ETanXCfiQPAv` |
| policy-agent | get_policy | `ev_MOCK_mtyRurgcozuYLPMg6YmyfHXk-MHHGxKQ` |

Ngày giao trong order là 08/01/2018 17:35:24; tracking ghi 09/01/2018 19:35:24. Policy data_sources ưu tiên shipment, nên output ghi data_conflicts cho delivered_at, selected_source=shipment và CARRIER_TRACKING_AUTHORITATIVE. Hạn giao 18/12/2017; dùng ngày tracking thì trễ 22 ngày lịch. Bàn giao carrier lúc 29/11/2017 18:59:01, trước shipping_limit_date 04/12/2017 03:31:44, nên trách nhiệm thuộc logistics_provider `carrier_loggi`.

Kết luận `late_delivery_logistics`, refund freight 14.10 BRL, action REFUND_SHIPPING_FEE, confidence 0.94. Confidence thấp hơn mức 0.98 dùng cho nhánh giao trễ không có conflict vì nguồn ghi ngày giao khác nhau. Đây là mức đặt theo quy tắc, chưa được hiệu chỉnh bằng tập đánh giá độc lập.

### 3.3 `L3A_MOCK_047`: lỗi routing đã sửa

Khách hỏi “Where is the refund for canceled order c94939ec208457c136427d40ea7bb4cf?”. Bản dev ban đầu xét canceled trước refund complaint, nên ra canceled_order_paid. Trạng thái đơn không đủ để biết refund trước đó đang pending hay đã failed; xử lý như một yêu cầu hoàn mới có thể dẫn tới chỉ dẫn sai hoặc hoàn trùng.

Đã sửa thứ tự: nhận diện câu hỏi refund trước nhánh canceled, lấy get_refunds và policy refund_sla. Việc sửa diễn ra trước cả ba lần fault, thể hiện qua SHA chuyển từ `e9caf7135839` ở dev sang `440d621aeb43` ở dev-routing-review và các lần đo sau.

| Agent | Tool | evidence_ref |
|---|---|---|
| order-agent | get_order | `ev_MOCK_0ID-1lSB2AzpK0et1FTh9iOFeN-rlz_1` |
| refund-agent | get_refunds | `ev_MOCK_pszg_kh21cuei_Cy32sE3oxZDbZgOnQu` |
| policy-agent | get_policy | `ev_MOCK_-mP8dsqOhkCHfhXyP1YKyMx37sLVJeBD` |

Nguồn ghi refund `rf_8db69b37b0163805` failed, liên quan payment `pay_e9e4f3a180ceef26`, số tiền 517.64 BRL. Kết luận cuối `refund_failed`, payment_provider chịu trách nhiệm, action REISSUE_REFUND, confidence 0.97. Cần lưu ý routing còn dựa trên mẫu từ khóa tiếng Anh; một cách diễn đạt mới có thể vào nhánh khác. Hướng cải tiến là mở rộng kiểm thử câu diễn đạt và chỉ dùng phân loại để chọn bước lấy evidence, không dùng lời khách thay bằng chứng refund.

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | 91 đơn và 100 cases không đại diện phân bố sự cố thực tế. Không suy tỷ lệ 9 case thiếu evidence thành tỷ lệ thất lạc đơn của một sàn thật. |
| Lời khiếu nại sinh từ mẫu câu | Routing từ khóa hoạt động trên các câu mẫu đã chạy, chưa chứng minh hiểu tiếng Việt, lỗi chính tả, nhiều đơn hoặc nhiều ý trong cùng khiếu nại. |
| Gateway local, lỗi tiêm ngẫu nhiên theo fault-rate | Chưa có WAN latency, rate limit kéo dài hoặc outage tương quan. Không có fallback trong một run fault=0.2 không đảm bảo SLA sản xuất. |
| Chấm bằng scorer so với đáp án có sẵn | Schema/provenance PASS không đồng nghĩa mọi quyết định nghiệp vụ đúng. Chưa có điểm scorer riêng của Coach và chưa có người đánh giá độc lập; không tự gán 100 điểm. |

Giới hạn kỹ thuật: agent là các vai trò trong một tiến trình, verifier chưa đối soát độc lập mọi quan hệ entity/action. Demo dùng localhost và lưu state hội thoại trong RAM; chưa có authentication hay phân quyền cho triển khai công khai. Workflow không thực hiện giao dịch hoàn tiền thật.

## 5. Ghi nhận hỗ trợ

Codex hỗ trợ đọc yêu cầu, triển khai workflow và demo, chạy lệnh kiểm thử, tổng hợp số đo và soạn báo cáo. Nguồn tham chiếu: README, RULES, CHECKPOINTS, RUBRIC, SUBMISSION, schemas và tài liệu `docs/` của repo; đặc tả MCP Apps stable 2026-01-26 và AG-UI được đề bài dẫn; dữ liệu Olist và data-v2 của khóa học. Chưa ghi nhận trao đổi với người học khác hoặc buổi chấm của Coach. Các số liệu thí nghiệm và evidence trong bài do code chạy local sinh ra.

## 6. Bonus

Đã triển khai cả MCP Apps và AG-UI trong `advanced/`, hướng dẫn chạy ở [README](../../advanced/README.md).

MCP Apps: review_case trả assessment, refund, parties, conflicts, timeline và mapping evidence→agent; flag_case chỉ hiển thị cho app, ghi riêng và idempotent. Có kiểm tra case_id, reason_code, path traversal, ref không liên kết và client MCP in-process. Đã mở case 007, 021, 028 và đánh dấu 021 với SOURCE_CONFLICT trong lượt kiểm tra giao diện; thao tác này không được ghi là duyệt nghiệp vụ độc lập của người chấm.

AG-UI: gọi workflow thật, stream SSE với tool/step/state events, áp dụng JSON Patch, giữ output theo thread cho hỏi tiếp và kết thúc lỗi bằng RUN_ERROR. Demo fault=0.05 ngày 10/12/2026 lúc 16:43 ghi nhận case 021 có 2 retry và vẫn hoàn tất; câu hỏi “Hoàn bao nhiêu?” nhận 14.10 BRL từ output đã có. Trace demo ghi tách khỏi trace nộp bài.

Kiểm thử: 65 test template PASS; 7 test bonus PASS; ruff trên workflow và các module Python bonus PASS. Hai test tích hợp bonus từng gặp ConnectError lúc gateway được dừng để khởi động lại; chạy lại khi server sẵn sàng thì cả 7 PASS. Không sửa test template để bỏ lỗi. `day24 verify --mssv 2A202604032` đã PASS cả 9 mục; ZIP chứa 100 outputs, 1701 trace events và 370 cited refs có provenance đúng key.

![AG-UI: hoàn tất sau 2 retry, timeline và hỏi đáp](images/agui-demo.jpg)

![MCP Apps: màn hình duyệt và đánh dấu](images/mcp-review.jpg)
