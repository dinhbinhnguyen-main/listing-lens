# Hướng Dẫn Sử Dụng — Rental Screenshot Analyzer

Hệ thống trích xuất thông tin bất động sản cho thuê từ ảnh chụp màn hình Facebook (tập trung khu vực Đà Lạt / Lâm Đồng), lưu trữ tập trung trong **SQLite** và tra cứu nhanh qua **CLI (Rich)** hoặc **Streamlit Web UI**.

---

## 1. Cài Đặt & Cấu Hình Môi Trường

### 1.1. Kích hoạt Conda Environment
Dự án chạy trong môi trường Conda riêng `listing-lens`:

```bash
conda activate listing-lens
cd ~/Dev/listing-lens
```

*(Nếu cài đặt trên máy mới)*:
```bash
conda create -y -n listing-lens python=3.11
conda activate listing-lens
pip install -r requirements.txt
```

### 1.2. Cấu hình API Key (`.env`)
Sao chép `.env.example` thành `.env` (nếu chưa có) và điền API key từ [Google AI Studio](https://aistudio.google.com):

```ini
# Key miễn phí chính (ưu tiên dùng trước)
GEMINI_API_KEY=AIzaSy...

# Tùy chọn: Chỉ bật nếu muốn tự động chuyển sang key/model trả phí khi TẤT CẢ model miễn phí hết quota
ALLOW_PAID_FALLBACK=false
GEMINI_PAID_API_KEY=

# Tùy chọn: Model mặc định và thời gian nghỉ giữa mỗi ảnh (giây)
GEMINI_PRIMARY_MODEL=gemini-3.8-flash
GEMINI_MIN_INTERVAL_SEC=4.5
```

---

## 2. Sử Dụng Qua CLI (`cli.py`)

Công cụ dòng lệnh hỗ trợ xử lý nhanh một hoặc nhiều ảnh/thư mục cùng lúc với giao diện **Rich** (thanh tiến trình, bảng kết quả có màu, tự động bỏ qua ảnh trùng SHA-256).

### 2.1. Phân tích ảnh & thư mục (`analyze`)
```bash
# Quét 1 hoặc nhiều file ảnh + thư mục (tự động quét đệ quy thư mục con)
python cli.py analyze ~/Downloads/img1.jpg ~/Desktop/dalat_screenshots/

# Quét tất cả ảnh PNG/JPG trong Downloads theo wildcard
python cli.py analyze ~/Downloads/Screenshot*.png

# Chạy thử không ghi vào SQLite và không copy ảnh vào data/images/
python cli.py analyze ~/Downloads/img1.jpg --dry-run

# In thêm toàn bộ JSON chi tiết sau khi chạy xong
python cli.py analyze ~/Downloads/img1.jpg --json

# Ép phân tích lại các ảnh đã từng nhập (ghi đè bản ghi cũ theo SHA-256)
python cli.py analyze ~/Desktop/dalat_screenshots/ --reprocess

# Chỉ định model ưu tiên khác hoặc bật Paid Fallback cho phiên chạy này
python cli.py analyze ~/Downloads/img1.jpg --model gemini-3.5-flash-lite --paid-fallback
```

### 2.2. Kiểm tra model, thống kê & tìm kiếm nhanh
```bash
# Liệt kê các model Gemini đang khả dụng trên API key của bạn
python cli.py models

# Xem thống kê tổng quan trong SQLite
python cli.py stats

# Tìm kiếm nhanh trên terminal (theo từ khóa, trạng thái, khoảng giá triệu VNĐ)
python cli.py search -k "Hoàng Diệu"
python cli.py search --status NEEDS_REVIEW
python cli.py search --min-price 3 --max-price 10 --limit 20
```

---

## 3. Sử Dụng Giao Diện Web (`app.py` — Streamlit)

Khởi động giao diện web chạy trên máy local:

```bash
conda activate listing-lens
cd ~/Dev/listing-lens
streamlit run app.py
```

### Các chức năng chính trên giao diện (nhãn tiếng Anh):
1. **Sidebar (`Filters & Settings`)**:
   - **Keyword Search**: Tìm theo địa chỉ, SĐT, tên người đăng, tên nhóm Facebook hoặc mô tả công năng.
   - **Status**: Lọc `ALL`, `NEEDS_REVIEW` (thiếu giá/SĐT/có sang nhượng), `OK`, `REVIEWED`.
   - **Property Type**: Lọc đa chọn (`VILLA`, `APARTMENT`, `WHOLE_HOUSE`, `ROOM`, `COMMERCIAL`, `OTHER`).
   - **Min / Max Rent (M VND)**: Lọc khoảng giá thuê/tháng và tùy chọn `Include listings without price`.
   - **Gemini AI Settings**: Chọn model ưu tiên và bật/tắt `Allow Paid Fallback`.
2. **Tab `Listings Explorer & Review`**:
   - Xem KPI tổng hợp và bảng danh sách kết quả từ SQLite.
   - Bấm chọn 1 dòng để xem **Screenshot Preview** cỡ lớn ở cột trái.
   - Bấm **`Open in Preview`** để mở ảnh bằng ứng dụng Preview của macOS, hoặc **`Reveal in Finder`** để mở thư mục chứa ảnh đã lưu.
   - Chỉnh sửa nhanh thông tin ở cột phải và bấm **`Save Changes`** hoặc **`Save & Mark Reviewed`**.
   - Mở **`View Raw AI JSON`** để đối chiếu dữ liệu gốc AI trả về.
3. **Tab `Import Screenshots`**:
   - **Drag & Drop Images**: Kéo thả nhiều ảnh chụp màn hình trực tiếp vào trình duyệt để phân tích.
   - **Scan Local File or Folder**: Nhập đường dẫn thư mục trên máy để quét hàng loạt.

---

## 4. Cơ Chế Lưu Trữ, Khử Trùng & Fallback AI

- **Khử trùng & Copy ảnh**: Mỗi ảnh mới được tính mã băm `SHA-256`. Nếu chưa có trong database, hệ thống tự động copy vào `data/images/YYYY/MM/<hash16>.<ext>` và lưu đường dẫn này vào SQLite (`data/listings.db`, chế độ WAL). Nếu ảnh đã tồn tại, hệ thống tự động **SKIP** để không tốn quota API.
- **Fallback AI 2 tầng**:
  - **Tầng 1 (Miễn phí)**: `gemini-3.8-flash` → `gemini-3.5-flash-lite` → `gemini-3.6-flash` → `gemini-flash-latest` → `gemini-flash-lite-latest`.
  - **Tầng 2 (Trả phí — chỉ chạy khi bật `ALLOW_PAID_FALLBACK=true` hoặc `--paid-fallback` và toàn bộ Tầng 1 đều lỗi/hết quota)**: chuyển sang `GEMINI_PAID_API_KEY` (hoặc `gemini-pro-latest`) và gắn nhãn `[PAID]` vào cột model.

---

## 5. Kiểm Thử (Unit Tests)

```bash
conda activate listing-lens
cd ~/Dev/listing-lens
python -m unittest discover -s tests -v
```
