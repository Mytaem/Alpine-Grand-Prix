# Alpine Grand Prix

Game đua xe 3D trên Windows, viết bằng Python và Panda3D. Lái bằng bàn phím hoặc nghiêng hai tay trước webcam. Chơi một mình, đua với AI hoặc chia đôi màn hình cho hai người.

## Chạy lần đầu

Cài Python 3.11 hoặc 3.12 bản 64-bit. Mở PowerShell trong thư mục dự án. Ví dụ với Python 3.12:

```powershell
py -3.12 -m venv .venv-game
.\.venv-game\Scripts\python.exe -m pip install -r requirements-game.txt
.\run_game.bat
```

Chọn **Chơi → Luyện tập → Bàn phím → Bắt đầu**. Giữ **W** để tăng ga, **S** để phanh, **A/D** để lái. Nhấn **Esc** để tạm dừng hoặc rời cuộc đua.

## Webcam

```powershell
.\.venv-game\Scripts\python.exe -m pip install -r requirements-camera.txt
.\run_game.bat --hands --camera 0
```

Ở màn hình Chuẩn bị, chọn webcam của bạn và giơ hai tay để kích hoạt nút **Bắt đầu**. Có thể đổi thiết bị ngay trong game. Lệnh **run_webcam.bat** chọn thiết bị số 2 theo cấu hình máy phát triển.

## Gara và chế độ đua

Vào **Gara** để chọn một trong sáu màu sơn và xoay xe xem trước. Màu đã chọn được lưu trên máy và áp dụng cho xe P1 trong cuộc đua, trên bản đồ và khi xem lại.

| Chế độ | Mục tiêu |
| --- | --- |
| Luyện tập | Chạy tự do hoặc săn huy chương ở bốn khúc cua |
| Đua tính giờ | Cải thiện thời gian vòng và đua với bóng ma |
| Grand Prix | Vượt năm đối thủ AI |
| Hai người | Đối đầu trên màn hình chia đôi, có thể thêm AI |

Để tập riêng một khúc cua, vào **Chơi → Luyện tập**, bấm **Chạy tự do ›** để chọn cua rồi bắt đầu. Xe xuất phát cách cổng xanh 90 m. Đồng hồ tính từ cổng xanh đến cổng vàng, với mốc huy chương ngay trên HUD. Sau đích, xem tốc độ vào và ra cua, thời gian so với kỷ lục cá nhân và mức cần cải thiện để đạt huy chương kế tiếp. Chọn **Đua lại** hoặc **Cua kế tiếp** để tiếp tục.

Game lưu kỷ lục trên máy theo từng cua và từng kiểu lái. **Dễ lái** có mốc riêng cho cả bàn phím và webcam. Lượt có bật tự lái chỉ dùng để luyện tập.

Nhấn **V** khi đua để chuyển giữa hai góc bám đuôi và góc nắp ca-pô. Ở góc nắp ca-pô, tầm nhìn đi theo độ dốc của đường. Vệt cao su trên nhựa đường bám theo quỹ đạo qua cua.

Phông núi xa Col du Lac là ảnh toàn cảnh tạo bằng ImageGen, đóng gói cùng game. Xe, đường đua, sườn đồi gần và âm thanh được dựng bằng mã nguồn.
