# Cài đặt VANBAN AI trên Windows

1. Sao chép toàn bộ thư mục `VANBAN_AI` sang máy mới; giữ nguyên thư mục `models`.
2. Kết nối Internet, mở `CaiDat_VANBAN_AI.bat` và chờ cài đặt hoàn tất.
3. Bộ cài tự tìm Python 64-bit tương thích (3.11–3.13) trên máy. Nếu chưa có, bộ cài cài Python 3.13 bằng winget hoặc tải bản Windows mới nhất còn được python.org cung cấp; sau đó tạo môi trường Python riêng, cài thư viện OCR, Tesseract, dữ liệu tiếng Việt và LibreOffice, rồi tạo `VANBAN_AI.exe` trên Desktop.
4. Mở `VANBAN_AI.exe` để chạy giao diện. Tài liệu được phân loại lưu trong `Desktop\ĐÃ PHÂN LOẠI`.

## Cây thư mục phân loại

Khi nhận diện được cấp cơ quan, tài liệu được xếp theo cấu trúc:

- `TRUNG ƯƠNG\<cơ quan>\<loại văn bản>`
- `CẤP TỈNH, THÀNH PHỐ\<tỉnh hoặc thành phố>\<cơ quan>\<loại văn bản>`
- `CẤP XÃ\<tỉnh hoặc thành phố>\<UBND/HĐND xã, phường hoặc đặc khu>\<loại văn bản>`

Danh mục quan hệ giữa tệp YAML cấp xã và tỉnh/thành nằm trong
`administrative_units\jurisdictions.yaml`. Nếu một tên xã/phường trùng ở nhiều
tỉnh hoặc không có đủ dữ liệu để xác định tỉnh, hệ thống đưa tài liệu vào
`CẦN XÁC NHẬN` thay vì tự chọn một nơi.
Nếu cơ quan chỉ được suy ra từ tên tệp nhưng tiêu đề đầu trang cho thấy cơ
quan cấp xã khác, tài liệu cũng được đưa vào `CẦN XÁC NHẬN`.

Bộ cài cần Internet để tải Python khi thiếu, thư viện, Tesseract, LibreOffice và dữ liệu ngôn ngữ; Windows có thể yêu cầu quyền cài ứng dụng. Log cài đặt nằm trong `setup.log`. Không xóa thư mục `models` vì hệ thống cần các trọng số OCR đi kèm.
