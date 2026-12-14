# Hướng dẫn Sử dụng Agent Kit (`ak`) & Mission Control UI

Tài liệu này hướng dẫn chi tiết cách vận hành hằng ngày bộ **Agent Kit v1.0** — bao gồm quy trình **Adaptive 3-Tier**, **4 cổng Test & Multi-Agent Review**, hệ thống **Học hỏi & Cá nhân hóa 3 tầng**, và công cụ trực quan hóa **Agent Kit Mission Control** (chạy song song trên Antigravity Side Pane và Trình duyệt Web).

---

## 1. Cài đặt Một lần & Khởi tạo cho Dự án Mới

### 1.1. Cài đặt gói `ak` và đồng bộ Plugins lên Antigravity
Chạy một lần tại thư mục gốc của bộ Kit:
```powershell
python -m pip install -e .
ak install-global
```
Lệnh `ak install-global` sẽ cài 4 Native Plugins vào `~/.gemini/config/plugins/`:
- `ak-core`: Khung điều phối 3-Tier, Tường lửa an toàn `PreToolUse`, Context Slicer, và Bộ nhớ học hỏi 3 tầng.
- `ak-mission-control`: Giao diện trực quan hóa DAG, Cổng Test/Review và Learning Hub ngay trong Antigravity.
- `ak-pack-data-eng`: Luật, Specialist Reviewers và Skills cho PySpark / Spark SQL / Delta Lake / Fabric / Databricks / `.ipynb`.
- `ak-pack-backend-jvm`: Luật, Specialist Reviewers và Skills cho Java / Spring Boot / JPA / PostgreSQL / REST & OpenAPI.

### 1.2. Áp dụng vào bất kỳ dự án Data Engineering / Backend nào
- **Chế độ 1 — Shared Plugins Portable (Khuyến nghị mặc định, giữ repo cực sạch & chạy đa máy):**
  ```powershell
  ak --repo "D:\Path\To\Project" init --id my-platform --name "My Data & API Platform" --packs ak-pack-data-eng ak-pack-backend-jvm
  ak --repo "D:\Path\To\Project" link
  ak --repo "D:\Path\To\Project" doctor
  ```
  Mặc định, `ak link` ghi `"path": "~/.gemini/config/plugins"` vào `.agents/plugins.json` và dùng đường dẫn tương đối `.agents/postgres-mcp-overrides.txt` trong `.agents/mcp_config.json` (nếu dự án có file overrides này). Nhờ vậy **không có đường dẫn tuyệt đối theo ổ đĩa (`C:/`, `D:/`) bị commit lên Git**.
  *(Nếu bạn đang sửa code plugin trong `su_with_agent` và muốn trỏ thẳng vào checkout local để test nóng, dùng `ak link --local-source --force` nhưng không commit path local này.)*
- **Chế độ 2 — Self-Contained Vendoring (Khi cần đóng gói đẩy lên Git cho đồng đội chưa cài Kit):**
  ```powershell
  ak --repo "D:\Path\To\Project" vendor
  ```

### 1.3. Sử dụng cùng một Repo dự án trên nhiều máy khác nhau (Multi-Machine Setup)
Khi chuyển sang máy mới (Windows, macOS hoặc Linux, dù để repo ở ổ `C:\`, `D:\git\`, hay bất kỳ thư mục nào), bạn chỉ cần cài Agent Kit **một lần duy nhất** trên máy đó:
```powershell
git clone <url-repo-su_with_agent>
cd su_with_agent
python -m pip install -e .
ak install-global
```
Sau đó mở repo dự án (đã được `ak link` từ trước) và kiểm tra:
```powershell
ak --repo "D:\Path\To\Project" doctor
```
- **Không cần** sửa `.agents/plugins.json`, `.agents/mcp_config.json` hay chạy lại `ak link` — không phát sinh `git diff` hay conflict giữa các máy.
- Khi `su_with_agent` có bản cập nhật mới, trên mỗi máy chỉ cần `git pull` trong `su_with_agent` rồi chạy lại `ak install-global`.

---

## 2. Cơ chế 4 Cổng Test & Multi-Agent Review nằm ở đâu?

Trong Agent Kit v1.0, **Test và Review là các cổng chặn cứng bằng mã nguồn (Unforgeable State Guards)**, không phải lời nhắc suông bằng văn bản. Agent **bị từ chối chuyển trạng thái** nếu nhảy cóc qua cổng Test hoặc còn lỗi `P0`/`P1` chưa xử lý.

### 2.1. Phân bổ Cổng theo 3 Tier

| Cổng kiểm soát | Lệnh thực thi | Ai đảm nhận | Tier 0 (Hotfix ≤2 files) | Tier 1 (Feature / Bugfix chuẩn) | Tier 2 (Đổi Grain / CDC / MERGE / Cross-System) |
|---|---|---|---|---|---|
| **Cổng 1: Deterministic Local Test** | `ak verify [--task <id>]` | CLI tất định (0 LLM token): AST, Ruff, Pytest contract, SQLFluff, Notebook schema, Maven Testcontainers, Secret Scan | **Bắt buộc** | **Bắt buộc** (Phải PASS trước Cổng 2) | **Bắt buộc** (Phải PASS trước Cổng 2) |
| **Cổng 2: Parallel Specialist Review** | `ak route <id> --emit-workflow` → `run_workflow` → `ak gate ingest-review` | 2–6 Antigravity Specialist Subagents (`pro` & `flash`) chạy **song song** ở chế độ chỉ-đọc | Bỏ qua | **Bắt buộc** (Tối đa 2 vòng sửa lỗi) | **Bắt buộc** (Tối đa 2 vòng sửa lỗi) |
| **Cổng 3: Cross-Model Adversarial Gate** | `ak gate risk <id>` | **Claude Fable (`claude-fable-5-2` Medium)** chạy headless độc lập, ký băm SHA-256 từng file đã duyệt | Bỏ qua | Tùy chọn | **Bắt buộc** (Phải PASS sau Cổng 1 & 2) |
| **Cổng 4: Runtime Proof & Smoke** | `ak probe` + Runbook tiếng Việt | Hybrid Read-Only SQL Probe (Postgres tự động / Fabric SQL + Fallback) + Xác nhận của bạn | Bỏ qua | Khi có signal `runtime_proof_required` | **Bắt buộc** |

### 2.2. Các Luật Thép Bảo Vệ Chất Lượng
1. **Test-Before-Review Guard**: Nếu `gates.local_verify` chưa đạt `pass` (ví dụ chưa chạy `ak verify` hoặc chỉ chạy thử với cờ `--diagnostic`), lệnh `ak gate ingest-review` và `ak gate risk` sẽ **báo lỗi từ chối ngay lập tức**.
2. **Blocking Severity (`P0` / `P1`)**:
   - `P0`: Mất/hỏng dữ liệu, sai lệch trạng thái không thể hồi phục, vi phạm tính lũy đẳng (non-idempotent), lộ thông tin mật.
   - `P1`: Lỗi chạy thực tế, hỏng cơ chế retry/watermark/khóa, sai lệch hợp đồng API/DDL, lỗi hiệu năng nghiêm trọng (N+1, Spark skew).
   - Khi còn bất kỳ finding `P0`/`P1` nào ở trạng thái `open`, task tự động bị đẩy về `implementing`. Chỉ chính bạn (`--by-user`) mới có quyền đánh dấu `accepted-risk`.
3. **Hiệu chỉnh Báo động giả (`rejected-false-positive`)**: Khi bạn hoặc agent đóng một finding với lý do `rejected-false-positive`, hệ thống tự động ghi nhận vào hàng đợi học hỏi để các lần review sau không lặp lại cảnh báo sai đó.

---

## 3. Hướng dẫn Sử dụng Công cụ Trực quan hóa `Agent Kit Mission Control`

Công cụ **Mission Control** dùng chung **1 Event Bus (`.ai/events.jsonl` + `task.yaml` + `episodes.db`)** và cung cấp **2 mặt hiển thị đồng bộ** tùy theo thói quen làm việc của bạn:

### 3.1. Mặt hiển thị 1 — Mở ngay bên trong Antigravity (Native MCP App)
Không cần mở trình duyệt ngoài, không làm phình token của model (toàn bộ 5 công cụ tương tác nút bấm đều gắn `visibility: ["app"]`, ẩn hoàn toàn khỏi prompt của LLM):
- **Cách mở 1 (Từ giao diện Antigravity):** Bấm nút **`+`** trên thanh **Side Pane** bên phải (hoặc mục **Agent Kit Mission Control** ở thanh Sidebar bên trái).
- **Cách mở 2 (Qua khung chat):** Nhắn với agent: *"Mở Mission Control"* (agent gọi tool nhẹ `open_mission_control` và bảng điều khiển bật ngay ở khung bên phải).
- **Tính năng đặc quyền trong Antigravity:** Giao diện tự đổi màu theo Theme Sáng/Tối của IDE; khi bạn **click vào bất kỳ đường dẫn file nào** trong bảng Findings hoặc bảng SHA-256, file đó sẽ mở thẳng ra tab code ngay cạnh khung chat!

### 3.2. Mặt hiển thị 2 — Mở Web Dashboard Toàn màn hình Đa dự án (`ak ui`)
Rất hữu ích khi bạn cắm màn hình phụ thứ 2 hoặc muốn giám sát nhiều dự án Data/Backend cùng lúc:
```powershell
ak --repo "D:\Path\To\Project" ui --open-browser
```
- Mặc định chạy tại địa chỉ `http://127.0.0.1:8765` (đổi cổng bằng `--port 8899`).
- Kết nối **Live Server-Sent Events (SSE)**: Ngay khi agent chạy `ak task new`, `ak verify`, `ak gate spec`, `ak gate risk`, hoặc khi Hook chặn một lệnh `git push` trái phép, sơ đồ DAG trên trình duyệt **tự động đổi màu thời gian thực** không cần F5!

### 3.3. Cách đọc và thao tác trên 3 Tab của Mission Control

#### Tab 1: `1. Sơ đồ DAG 3-Tier`
- Thanh trên cùng cho phép bạn **chuyển đổi giữa các Dự án** đã đăng ký trên máy và chọn **Task** muốn soi.
- Hiển thị chuỗi 8 nút của quy trình (`1. Classify` → `2. Hybrid Evidence Probe` → `3. Architecture Spec` → `4. Main Implementation` → `5. Gate 1: Deterministic Test` → `6. Gate 2: Parallel Review` → `7. Gate 3: Adversarial Risk Gate` → `8. Runtime & Closeout`):
  - Viền **Xanh ngọc (`PASS`)**: Cổng đã vượt qua hợp lệ.
  - Viền **Vàng cam (`RUNNING` / `PENDING`)**: Nút đang thực thi hoặc đang chờ đến lượt.
  - Viền **Đỏ (`FIX_REQUIRED` / `EVIDENCE_REQUIRED` / `BLOCKED`)**: Phát hiện lỗi cần sửa hoặc thiếu dữ liệu probe.
  - Viền **Mờ (`NOT_REQUIRED`)**: Nút được tự động bỏ qua theo Tier để tiết kiệm token.
- Mỗi nút ghi rõ **Model thực tế** (ví dụ `claude-opus-5-5`, `claude-fable-5-2`, `gemini-pro`), mức **Effort**, và **Thời gian chạy (`ms`)**.
- Khung dưới bên trái liệt kê chi tiết các **Parallel Specialist Subagents** được route và lý do route; khung dưới bên phải là **Live Event & Firewall Stream** theo thời gian thực.

#### Tab 2: `2. Review & Test Gates`
- **Cột trái — Kết quả `ak verify` & Chữ ký SHA-256:**
  - Hiển thị từng lane kiểm tra (`json_syntax`, `python_ast`, `python_pytest`, `notebook_structure`, `sqlfluff_lint`, `secret_scan`), số lượng file đã quét và thông báo lỗi cụ thể nếu `FAIL`.
  - Hiển thị bảng đối chiếu mã băm **SHA-256** của từng file mã nguồn tại thời điểm Claude Fable đóng dấu duyệt Cổng 3.
- **Cột phải — Bảng Findings (`P0` – `P3`):**
  - Cho phép lọc nhanh **Chỉ P0 / P1 đang mở**, **Tất cả đang mở**, hoặc **Tất cả mức độ**, kèm ghi chú cách khắc phục (`note`).

#### Tab 3: `3. Learning Hub` (Cá nhân hóa & Tự sinh Kỹ năng)
- **Hàng đợi Đề xuất Học hỏi:** Mỗi khi kết thúc lượt chat (`Stop` hook) hoặc sau một chu kỳ sửa lỗi lặp lại ≥ 2 lần, các bài học mới (`user_memory`, `project_memory`) và file kỹ năng tự nháp (`skill` / `SKILL.md`) sẽ nằm chờ tại đây.
  - Bấm **`Duyệt`** (hoặc **`Duyệt tất cả`**) để ghi chính thức vào bộ nhớ / cài đặt thẳng vào `.agents/skills/<tên-skill>/SKILL.md`.
  - Bấm **`Từ chối`** nếu đề xuất chưa chuẩn, hoặc bấm **`Rollback Snapshot gần nhất`** để khôi phục nguyên trạng `USER.md` & `PROJECT_MEMORY.md` về bản sao lưu liền trước chỉ trong 1 cú click!
- **Ô Tìm kiếm FTS5:** Gõ bất kỳ từ khóa lỗi hoặc kỹ thuật nào từng gặp ở các dự án trước để tra cứu tức thì từ `episodes.db` (kho này tốn **0 token** khi khởi động phiên chat).
- **Thanh Ngân sách Ký tự (`USER.md` ≤ 1.500 chars, `PROJECT_MEMORY.md` ≤ 2.500 chars):** Giúp bạn kiểm soát trực quan dung lượng prompt luôn gọn nhẹ, sắc bén.

---

## 4. Bảng Tra cứu Nhanh Lệnh CLI `ak` Hằng ngày

```powershell
# Cắt lát thông minh file lớn (>20KB: .ipynb, .sql, .java, .py, .md)
ak toc path/to/notebook.ipynb
ak show path/to/notebook.ipynb cell:0-3
ak show path/to/notebook.ipynb def:transform_silver

# Phân loại Tier tự động & tạo Task mới
ak classify --files notebooks/job.ipynb sql/ddl.sql --signals data_model_change
ak task new sync-schema --title "Sync silver to serving DDL" --files notebooks/job.ipynb sql/ddl.sql --signals data_model_change

# Chạy Evidence Probe chỉ-đọc (tự che PII, giới hạn 50 dòng)
ak probe postgres_serving --id p01_counts --task <task-id> --query "SELECT COUNT(*) FROM apps.target"
ak probe fabric_dev --id p02_dups --task <task-id> --query "SELECT id, COUNT(*) FROM dbo.tbl GROUP BY id HAVING COUNT(*) > 1"

# Chạy 3 cổng chất lượng: Spec (Opus/Fable) -> Test tất định -> Parallel Review -> Adversarial Risk Gate
ak gate spec <task-id>
ak verify --task <task-id>
ak route <task-id> --emit-workflow
ak gate ingest-review <task-id> --input .ai/tasks/<task-id>/reviews/specialist-result.json
ak gate risk <task-id>

# Quản lý học hỏi bằng dòng lệnh & xuất báo cáo chốt lượt tiếng Việt
ak learn list
ak learn approve --all
ak memory search "MERGE"
ak memory rollback
ak closeout <task-id>

# Khởi động bảng điều khiển trực quan trên trình duyệt
ak ui --open-browser
```
