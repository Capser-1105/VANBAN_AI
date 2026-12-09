# Nghiên cứu mở rộng danh mục cơ quan và mẫu nhận diện (09/12/2026)

## Kết quả bổ sung

Danh mục cấp xã đang bao phủ 3.321 đơn vị hành chính. Lần cập nhật này bổ sung **238 tên cơ quan cấp tỉnh** cho 34 tỉnh/thành, gồm Thuế, Kho bạc Nhà nước, Bảo hiểm xã hội, Thống kê, Tòa án nhân dân, Viện kiểm sát nhân dân và Thi hành án dân sự. Một số tên viết tắt phổ biến được thêm làm alias; tên theo cơ cấu cũ được gắn cờ rà soát.

Đối với cơ sở ngành dọc có số hiệu và phạm vi quản lý riêng, danh mục chỉ thêm mẫu nhận diện tổng quát cho **Thuế cơ sở** và **BHXH cơ sở**. Không tự dựng 350 tên/địa bàn Thuế hoặc tối đa 350 BHXH cơ sở vì phạm vi quản lý có thể gộp nhiều xã và phải lấy từ danh sách chính thức.

Danh mục cấp xã hiện có các nhóm: Đảng ủy, MTTQ, Công an, Ban Chỉ huy quân sự, Văn phòng HĐND và UBND, Phòng Văn hóa - Xã hội, Phòng Kinh tế hoặc Phòng Kinh tế, Hạ tầng và Đô thị, Trung tâm Phục vụ hành chính công và các mẫu Trung tâm Cung ứng dịch vụ sự nghiệp công. Đã thêm mẫu Ban Quản lý dự án và Trạm Y tế cho địa bàn cấp xã, cùng một số biến thể tên phòng chuyên môn ở Hải Phòng.

Một số cơ quan có tên riêng nhưng danh sách chưa được đưa đầy đủ vào YAML được nhận diện theo họ tên: trường học; bệnh viện, trạm y tế và cơ sở y tế; đăng ký đất đai; đơn vị dịch vụ nông nghiệp; trung tâm dịch vụ công ích/văn hóa; Ban Quản lý dự án; Thuế cơ sở, BHXH cơ sở; TAND/VKSND và Phòng THADS khu vực. Hệ thống giữ nguyên tên đọc được từ văn bản và gắn `generic_template` cùng trạng thái `needs_review` để không tự gán nhầm tên chuẩn hoặc địa bàn.

Tên Trạm Y tế dựng theo từng xã cũng đã chuyển sang trạng thái cần xác minh. Sau sắp xếp, có nơi nhập nhiều trạm thành một trạm và tổ chức điểm trạm; vì vậy việc tạo tên theo mẫu giúp tìm ứng viên, nhưng không chứng minh mỗi xã có một đơn vị pháp lý mang đúng tên đó.

Tổng số tên duy nhất khi gộp `config.yaml` và các catalog YAML là **40.992**. Danh mục hiện chứa cả tên cơ quan, alias và mẫu cần rà soát; con số này không có nghĩa toàn bộ là 40.992 cơ quan đang hoạt động riêng biệt.

## Quy tắc xác minh và an toàn nhận diện

- Tên cơ quan cấp tỉnh theo cơ cấu hiện hành được thêm với tên chuẩn và viết tắt.
- Mẫu có thể thay đổi theo quyết định địa phương mang `verification_status: model_alias_requires_local_confirmation`.
- Alias có khả năng là tên cũ hoặc tên biến thể được lưu thành `provisional_aliases`; hệ thống không xem chúng là bằng chứng xác nhận pháp lý.
- Khi không có một tên cụ thể để đối chiếu, họ tên nhận diện sinh ứng viên `generic_template` và bắt buộc xem lại.
- Mô hình Trung tâm dịch vụ sự nghiệp công có tên gọi khác nhau giữa các địa phương. Trung tâm Dịch vụ tổng hợp, Trung tâm Công ích và các tên gần nghĩa được giữ là ứng viên. Ví dụ nguồn của xã Tam Giang, Cà Mau dùng tên Trung tâm Công ích.
- Hà Nội có mô hình phục vụ hành chính công cấp thành phố kèm điểm phục vụ; không tạo một trung tâm cấp xã giả định ở mọi phường/xã.

## Nguồn chính thức đã đối chiếu

- [Danh sách 34 đơn vị hành chính cấp tỉnh hiện hành](https://xaydungchinhsach.chinhphu.vn/chi-tiet-34-don-vi-hanh-chinh-cap-tinh-tu-12-6-2025-119250612141845533.htm) và [danh sách 3.321 đơn vị hành chính cấp xã](https://xaydungchinhsach.chinhphu.vn/danh-sach-3321-don-vi-hanh-chinh-cap-xa-tai-34-tinh-thanh-sau-sap-xep-sap-nhap-119250710102358656.htm).
- [Cơ cấu Thuế, Kho bạc Nhà nước và Thống kê theo 34 tỉnh/thành](https://xaydungchinhsach.chinhphu.vn/bo-tai-chinh-sap-xep-lai-co-quan-thue-kho-bac-thong-ke-bao-hiem-xa-hoi-119250505161541675.htm); [danh mục 34 Thuế tỉnh/thành và 350 Thuế cơ sở](https://xaydungchinhsach.chinhphu.vn/ma-dinh-danh-dien-tu-cua-34-thue-tinh-thanh-pho-va-350-thue-co-so-tu-1-10-2026-119261007162534354.htm).
- [BHXH Việt Nam: 34 BHXH cấp tỉnh và tối đa 350 BHXH cơ sở](https://baohiemxahoi.gov.vn/tintuc/Pages/bao-hiem-y-te-hocsinh-sinhvien.aspx?CateID=0&ItemID=25085&OtItem=date).
- [Nghị quyết 81/2025/UBTVQH15: 34 TAND cấp tỉnh và 355 TAND khu vực](https://vbpq.toaan.gov.vn/webcenter/ShowProperty?nodeId=%2FUCMServer%2FTAND363490); hệ thống TAND/VKSND khu vực vận hành đồng bộ theo cơ cấu tư pháp mới.
- [Bộ Tư pháp: 34 cơ quan Thi hành án dân sự cấp tỉnh và 355 Phòng THADS khu vực](https://old-thads.moj.gov.vn/cantho/noidung/tintuc/Lists/ThongTinKhac/View_Detail.aspx?ItemID=87).
- [Chính phủ: chuyển giao Trạm Y tế về UBND cấp xã và các phương án tổ chức theo địa phương](https://xaydungchinhsach.chinhphu.vn/sap-xep-to-chuc-lai-chuyen-giao-toan-bo-tram-y-te-ve-cap-xa-11926010322043215.htm); [mô hình Thanh Hóa từ tháng 4/2026](https://xaydungchinhsach.chinhphu.vn/sap-xep-co-so-y-te-ket-thuc-hoat-dong-trung-tam-y-te-cac-tram-y-te-cua-thanh-hoa-hoat-dong-theo-mo-hinh-moi-tu-1-4-2026-119260329152748616.htm).
- [Chính phủ: tổ chức lại, thành lập Ban Quản lý dự án trực thuộc UBND xã/phường](https://xaydungchinhsach.chinhphu.vn/hop-nhat-to-chuc-lai-thanh-lap-cac-ban-quan-ly-du-an-thuoc-ubnd-xa-phuong-119260204151227643.htm).
- [Hải Phòng: các biến thể Phòng chuyên môn cấp xã trong năm 2026](https://xaydungchinhsach.chinhphu.vn/khan-truong-to-chuc-lai-thanh-lap-moi-phong-chuyen-mon-thuoc-ubnd-cap-xa-119260623141114424.htm).
- [UBND xã Tam Giang, Cà Mau: quyết định thành lập các đơn vị sự nghiệp công lập cấp xã](https://tamgiang.camau.gov.vn/thoi-su-chinh-tri/hoi-nghi-cong-bo-quyet-dinh-thanh-lap-cac-don-vi-su-nghiep-cong-lap-thuoc-ubnd-xa-va-cong-tac-ca-127211).
- [Chính phủ: mô hình đơn vị sự nghiệp công cấp xã](https://xaydungchinhsach.chinhphu.vn/khan-truong-sap-xep-bo-tri-nhan-su-khuyen-nong-van-phong-dang-ky-dat-dai-ve-cap-xa-quan-ly-thanh-lap-don-vi-su-nghiep-cap-xa-119251110154638451.htm); [Nghị định 150/2025/NĐ-CP về cơ quan chuyên môn cấp xã](https://vanban.chinhphu.vn/?classid=0&docid=213923&pageid=27160); [hướng dẫn mô hình Trung tâm Dịch vụ tổng hợp của Đồng Nai](https://dongnai.gov.vn/vi/news/kinh-te-xa-hoi/huong-dan-tam-thoi-chuc-nang-nhiem-vu-co-cau-to-chuc-cua-trung-tam-dich-vu-tong-hop-cac-dia-phuong-57164.html).

## Giới hạn cần ghi nhớ

Catalog này mở rộng khả năng nhận diện, nhưng chưa phải danh bạ pháp lý đầy đủ cho từng trường học, bệnh viện, cơ sở y tế, Thuế/BHXH cơ sở, TAND/VKSND khu vực và Phòng THADS khu vực. Những đơn vị đó cần được nạp từ phụ lục quyết định hoặc danh sách chính thức, có hiệu lực và phạm vi quản lý. Khi chưa có dữ liệu này, hệ thống chỉ đề xuất ứng viên để người dùng xác nhận.
