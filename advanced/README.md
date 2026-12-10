# Demo MCP Apps và AG-UI

Hai phần dùng chung kết quả của workflow, không cần LLM hoặc GPU. Chạy từ thư mục gốc repo sau khi cài `pip install -e ".[dev,advanced]"` trong môi trường ảo.

## Chạy giao diện

Terminal 1: khởi động Evidence Gateway ở cổng riêng, có thể tiêm lỗi để xem retry:

```powershell
.venv\Scripts\day24.exe mock-server --port 8025 --fault-rate 0.05
```

Terminal 2: đặt endpoint rồi mở ứng dụng:

```powershell
$env:MCP_ENDPOINT = 'http://127.0.0.1:8025/mcp'
.venv\Scripts\python.exe -m uvicorn advanced.agui:app --host 127.0.0.1 --port 8027
```

Mở <http://127.0.0.1:8027/>. Nhập `L3A_MOCK_021`, chọn **Bắt đầu điều tra**, theo dõi timeline và kết luận. Hỏi “Hoàn bao nhiêu?” để dùng state của lượt trước. Chọn **Mở kết quả để duyệt**, xem evidence, chọn reason code và đánh dấu. Cần chạy `day24 run --note final` trước để có outputs và trace cho màn hình review.

## MCP Apps

`review.py` đăng ký `review_case`, `list_cases`, `list_flagged` và `flag_case`. `review_case` liên kết resource `ui://case-review/review.html` có MIME `text/html;profile=mcp-app`. Tool ghi cờ chỉ hiển thị cho App. `review.html` khởi tạo JSON-RPC với host, nhận tool result và gọi `flag_case` qua host; không tự đọc filesystem. Cặp case/reason được lưu idempotent vào `review/flags.jsonl`.

Host ở `agui.py` gọi review tools qua MCP Client/Server trong bộ nhớ. Có thể nối MCP host hỗ trợ Apps tới stdio server bằng lệnh `.venv\Scripts\python.exe -m advanced.review` (working directory là repo).

## AG-UI

`POST /run` stream SSE: RUN_STARTED, STEP_STARTED/FINISHED, TOOL_CALL_START/ARGS/END/RESULT, STATE_SNAPSHOT/DELTA và RUN_FINISHED hoặc RUN_ERROR. Điều tra gọi workflow thật qua ResilientGateway; số retry lấy từ gateway. Follow-up dùng output lưu theo thread, trả lời có quy tắc về hoàn tiền, trách nhiệm và evidence. Không có mô hình hội thoại mở. Khi client ngắt kết nối, worker được hủy.

## Kiểm chứng

```powershell
.venv\Scripts\python.exe -m pytest advanced/test_advanced.py -q
```

Trước khi chạy test tích hợp, khởi động gateway với `day24 mock-server --port 8024` và endpoint trong .env trỏ tới cổng này.

7 test kiểm tra metadata/resource, evidence không liên kết, chặn path traversal, cờ idempotent, thứ tự AG-UI và state/follow-up, terminal error. Các case 007, 021 và 028 đã được mở trên giao diện; case 021 được gắn cờ SOURCE_CONFLICT trong lượt kiểm tra chức năng. Đây là thao tác kiểm thử giao diện, không phải đánh giá độc lập của người chấm.

Ảnh: [Timeline và hỏi đáp](../report/individual/images/agui-demo.jpg), [MCP review](../report/individual/images/mcp-review.jpg).

## Giới hạn triển khai

Ứng dụng chỉ bind localhost; chưa có đăng nhập, phân quyền nhiều người, TLS hay kho state bền vững. Không public trực tiếp lên Internet. File `requirements-tested.txt` ghi các phiên bản đã chạy; requirements của template vẫn là nguồn cài đặt chính. Fault ngẫu nhiên nên một case có thể không gặp retry; số đo chính thức nằm trong `results/runs.csv`.
