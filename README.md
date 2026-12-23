# DropQueue

Tự xem kênh Twitch để tích phút và nhận Drops, quản lý qua trang web.

## Chạy

```
docker compose up -d --build
```

Mở http://localhost:7900. Cổng chỉ mở trên máy này vì trang không có mật khẩu.

## Phát hành bản mới

1. Tăng số trong `app/version.json`.
2. Đẩy lên nhánh `main`.

App kiểm tra mỗi giờ, tải thư mục `app/`, chạy thử rồi tự khởi động lại. Bản không khởi động được sau 3 lần sẽ bị bỏ, app quay về bản trong image.
Repo private cần GitHub token (fine-grained, chỉ quyền Contents: Read-only) ở trang Cài đặt.
Nếu đổi `requirements.txt` hoặc `Dockerfile` thì phải chạy lại lệnh ở trên.

## Test

```
docker compose build
docker run --rm -v "${PWD}:/src" -w /src dropqueue:latest python -m unittest
```
