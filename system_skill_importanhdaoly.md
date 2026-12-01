# System Skill: Import Ảnh Đạo Lý vào Google Sheet

Tài liệu này là **Skill / Hướng dẫn chuẩn** để AI Agent đọc ảnh chụp trang sách đạo lý, trích xuất văn bản tiếng Việt (Ảnh → Text), loại bỏ các thành phần thừa và ghi nối tiếp vào Google Sheet nguồn của ứng dụng **Auto Reel Sách Hay Mỗi Ngày**.

---

## 1. Thông tin Google Sheet đích

Theo cấu hình đồng bộ tại `core/quote_sync.py`:

- **Spreadsheet ID**: `1Ku40G9gH89W7eRpN6u6NAYnxj2hGf8Gv-QL_34a2teI`
- **URL**: `https://docs.google.com/spreadsheets/d/1Ku40G9gH89W7eRpN6u6NAYnxj2hGf8Gv-QL_34a2teI/edit`
- **Tên tab (Sheet)**: `Đạo lý hay mỗi ngày`
- **Cột dữ liệu**: Cột `A` (`A:A`), mỗi câu đạo lý nằm trên **1 ô** ở cuối danh sách hiện có.
- **Công cụ ghi**: Plugin Antigravity **Google Sheets** (`antigravity-plugins-official/plugin/gsheets`).
  - *Lưu ý*: `core/quote_sync.py` trong app chỉ đọc công khai (read-only). Việc ghi mới phải thực hiện qua plugin `gsheets` sau khi người dùng đã cài đặt và đăng nhập tài khoản Google có quyền sửa Sheet.

---

## 2. Quy tắc xử lý file ảnh nguồn

- **Định dạng hỗ trợ**: `.jpg`, `.jpeg`, `.png`, `.webp`.
- **Thứ tự đọc**: Sắp xếp theo tên file tăng dần để giữ đúng thứ tự chụp.
- **Bảo toàn file gốc**: **Không** xóa, đổi tên hay di chuyển ảnh gốc trong thư mục nguồn (ví dụ: `c:\Users\thvvi\Desktop\daolymoingay`).

---

## 3. Quy tắc trích xuất & làm sạch text (Ảnh → Text)

Khi đọc từng ảnh trang sách (ví dụ mẫu tại `c:\Users\thvvi\Desktop\daolymoingay`), AI Agent phải trích xuất chính xác phần nội dung câu đạo lý tiếng Việt và tuân thủ các quy tắc lọc sau:

### 3.1. Thành phần bắt buộc BỎ
1. **Tiêu đề đầu trang**: Bỏ dòng chữ `"Đạo lý hay mỗi ngày"` (mọi biến thể viết hoa/thường).
2. **Dấu ngoặc kép trang trí mở đầu**: Bỏ ký tự `“` (hoặc `"`) đứng tách biệt ở góc trên bên trái khung trích dẫn.
3. **Số trang**: Bỏ số trang nằm ở góc dưới trang sách (ví dụ: `128`, `129`, ...).
4. **Trang đối diện / chữ tiếng Anh**: Bỏ toàn bộ chữ tiếng Anh hoặc nội dung trang bên cạnh lọt vào rìa ảnh.
5. **Nhiễu thị giác**: Bỏ các ký tự mờ xuyên thấu từ mặt sau trang giấy.

### 3.2. Định dạng văn bản đầu ra (tương thích `core/paginator.py`)
1. **Nối dòng ngắt theo khổ sách thành 1 đoạn liền mạch**:
   - Trong sách, một câu dài bị xuống dòng nhiều lần theo chiều rộng khung giấy. Khi xuất ra text, **nối các dòng này lại thành 1 đoạn văn liền mạch**, cách nhau bằng đúng 1 khoảng trắng.
   - *Lý do*: App Auto Reel quy ước hễ có ký tự xuống dòng (`Enter`) thì `core/paginator.py` sẽ chia mỗi dòng thành một cảnh thủ công riêng. Nối liền mạch giúp app tự động chia cảnh cân đối (12–18 từ/cảnh, tối đa 24 từ) theo dấu câu.
   - Chỉ giữ xuống dòng (`\n`) nếu trên trang sách thực sự có **hai đoạn văn tách biệt có chủ đích**.
2. **Chuẩn hóa chuỗi**:
   - Chuẩn hóa Unicode **NFC**.
   - Xóa khoảng trắng thừa đầu/cuối; gộp nhiều khoảng trắng liên tiếp thành 1 khoảng trắng.
   - Giữ nguyên dấu câu chuẩn tiếng Việt (`.`, `,`, `;`, `:`, `?`, `!`, `…`).
3. **Xử lý trường hợp mờ / bị che khuất**:
   - Nếu có chữ bị ngón tay che, mất góc hoặc mờ không thể đọc chắc chắn 100%, **không tự bịa từ**. Đánh dấu rõ `[CẦN KIỂM TRA: ...]` ngay tại vị trí nghi ngờ và gắn cảnh báo trong bảng xem trước.

---

## 4. Quy tắc kiểm tra trùng lặp

Trước khi ghi vào Google Sheet:
1. Đọc toàn bộ cột `A` hiện có của tab `Đạo lý hay mỗi ngày` (qua plugin `gsheets`, hoặc đọc nhanh qua endpoint CSV công khai `gviz/tq?tqx=out:csv&sheet=Đạo+lý+hay+mỗi+ngày&range=A:A&headers=0`).
2. Chuẩn hóa từng câu để so sánh trùng lặp: Unicode **NFC**, trim hai đầu, gộp mọi chuỗi khoảng trắng/xuống dòng liên tiếp thành 1 khoảng trắng.
3. Nếu câu trích xuất trùng với một câu đã có trên Sheet **hoặc** trùng với một câu đã trích xuất trước đó trong cùng lô ảnh:
   - Đánh dấu trạng thái **`Trùng (bỏ qua)`** và không ghi lại vào Sheet.

---

## 5. Quy trình 5 bước thực thi dành cho AI Agent

Khi người dùng yêu cầu import ảnh đạo lý từ một thư mục (ví dụ: *"Import ảnh đạo lý từ `c:\Users\thvvi\Desktop\daolymoingay`"*):

1. **Bước 1 — Kiểm tra kết nối Google Sheets**:
   - Gọi `list_plugin_accounts` để kiểm tra plugin `gsheets` đã cài và đăng nhập chưa.
   - Nếu chưa có plugin hoặc chưa đăng nhập, hướng dẫn người dùng cài đặt/đăng nhập `antigravity-plugins-official/plugin/gsheets` trước khi thực hiện bước ghi. (Vẫn có thể trích xuất và hiện bảng xem trước trước).
2. **Bước 2 — Đọc & trích xuất ảnh**:
   - Liệt kê các file ảnh trong thư mục người dùng cung cấp.
   - Đọc từng ảnh và áp dụng đầy đủ quy tắc làm sạch ở **Mục 3**.
3. **Bước 3 — Đối chiếu trùng lặp**:
   - Lấy danh sách câu hiện có ở cột `A` tab `Đạo lý hay mỗi ngày` và lọc trùng theo **Mục 4**.
4. **Bước 4 — Trình bày bảng xem trước & chờ xác nhận**:
   - Hiển thị bảng gồm: `STT`, `Tên file`, `Nội dung câu đạo lý đã làm sạch`, `Trạng thái` (`Mới` / `Trùng (bỏ qua)` / `Cần kiểm tra`).
   - **Dừng lại chờ người dùng xác nhận** (hoặc chỉnh sửa các câu có cảnh báo) trước khi ghi vào Sheet.
5. **Bước 5 — Ghi nối tiếp vào Google Sheet & báo cáo**:
   - Sau khi người dùng đồng ý, dùng plugin `gsheets` ghi nối tiếp các câu `Mới` vào các hàng trống ngay dưới dữ liệu cuối cùng của cột `A` trong tab `Đạo lý hay mỗi ngày`.
   - Báo cáo số lượng câu đã ghi thành công, số câu bỏ qua do trùng, và nhắc người dùng có thể bấm nút **Cập nhật ngay** trên app Auto Reel (hoặc chờ chu kỳ tự động 30 phút) để nạp các câu mới.
