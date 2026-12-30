# Smart Irrigation & Energy Saving – CE339 N02

Hệ thống tưới cây tự động tiết kiệm năng lượng trên ESP32 (đề tài E4). Thiết bị đo độ ẩm đất, tự bật/tắt bơm, gửi dữ liệu qua MQTT lên dashboard và nhận lệnh điều khiển từ xa.

- **Mạch và firmware trên Wokwi:** <https://wokwi.com/projects/482747005494598657>
- **Video demo:** <https://drive.google.com/drive/folders/1MYF1ZGT-4mSaZvxumxMBD9O5XHNKpO5L>

## Chức năng

- Tưới tự động có trễ từ: bật khi đất < 30%, tắt khi đất > 60%, ở giữa thì giữ nguyên trạng thái.
- Dashboard hiển thị độ ẩm đất, nhiệt độ, độ ẩm không khí, số lần tưới và trạng thái bơm.
- Điều khiển bơm bằng nút trên mạch hoặc từ dashboard, có xác nhận (ACK) từ ESP32.
- Mất Wi-Fi thì lưu tạm tối đa 32 bản ghi, có mạng thì gửi bù.
- Tự tắt bơm sau 60 giây để tránh tưới quá mức.
- Chu kỳ thức – đo – gửi – ngủ, giữ trạng thái qua các lần ngủ.

## Sơ đồ khối

```mermaid
flowchart LR
    POT["Biến trở<br/>(độ ẩm đất)"] -->|GPIO34| ESP[ESP32]
    DHT[DHT22] -->|GPIO4| ESP
    BTN[Nút nhấn] -->|GPIO18| ESP
    ESP -->|GPIO26| RELAY["Relay (bơm)"]
    ESP -->|GPIO27| LED[LED]
    ESP <-->|MQTT| BROKER["Broker<br/>broker.hivemq.com"]
    BROKER <-->|MQTT| BACKEND["Backend<br/>FastAPI"]
    BACKEND --> CSV[(CSV)]
    BACKEND <-->|HTTP| WEB[Dashboard]
```

### Luồng giám sát

```mermaid
sequenceDiagram
    participant E as ESP32
    participant M as MQTT Broker
    participant B as Backend
    participant D as Dashboard
    E->>E: Đọc cảm biến, áp dụng luật tưới
    E->>M: ce339/N02/data
    M->>B: Chuyển tiếp dữ liệu
    B->>B: Kiểm tra và ghi CSV
    D->>B: GET /api/latest (mỗi 2 giây)
    B-->>D: Dữ liệu mới nhất
```

### Luồng điều khiển

```mermaid
sequenceDiagram
    participant D as Dashboard
    participant B as Backend
    participant M as MQTT Broker
    participant E as ESP32
    D->>B: POST /api/command
    B->>M: ce339/N02/cmd
    M->>E: Chuyển tiếp lệnh
    E->>E: Đổi trạng thái bơm hoặc chế độ
    E->>M: ce339/N02/status (ack)
    M->>B: Chuyển tiếp ACK
    D->>B: GET /api/latest
    B-->>D: Trạng thái đã xác nhận
```

## Cấu trúc thư mục

| Thư mục | Nội dung |
|---|---|
| `firmware/` | Code ESP32, sơ đồ mạch Wokwi, danh sách thư viện |
| `backend/` | Backend FastAPI; dashboard nằm trong `backend/static/` |
| `data/` | Dữ liệu cảm biến, độ trễ lệnh, bảng năng lượng, sai số dự báo |
| `tools/` | Script đo độ trễ lệnh và phân tích số liệu |
| `docs/` | Hợp đồng giao tiếp, tài liệu từng phần, ảnh minh chứng |

## Cách chạy

### 1. Backend và dashboard

Cần Python 3.10 trở lên. Chạy trên Linux hoặc WSL Ubuntu:

```bash
git clone https://github.com/TrinhY23/Smart-Irrigation-Energy-Saving-N02.git
cd Smart-Irrigation-Energy-Saving-N02
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
cd backend
../.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Mở <http://localhost:8000>, dashboard phải báo **MQTT: Đã kết nối**. Dữ liệu mới được ghi vào `backend/data/irrigation.csv`.

### 2. Mạch ESP32

**Wokwi web:** mở [project Wokwi](https://wokwi.com/projects/482747005494598657) và bấm Play. Nếu tạo project mới, chép `firmware/src/main.cpp` vào `sketch.ino`, cùng với `diagram.json` và `libraries.txt`.

**VS Code:** mở thư mục `firmware/` bằng PlatformIO, chạy `pio run`, rồi chọn *Wokwi: Start Simulator*.

Khi Serial báo `[MQTT] Connected`, dashboard chuyển sang **Online**.

> Mỗi thời điểm chỉ chạy **một** ESP32 và **một** backend, vì trùng Client ID sẽ làm chúng ngắt kết nối lẫn nhau.

### 3. Thử nhanh

| Thao tác | Kết quả |
|---|---|
| Vặn đất xuống dưới 30%, rồi lên trên 60% | Bơm bật, số lần tưới tăng 1, sau đó bơm tắt |
| Bấm Bật bơm / Tắt bơm / AUTO trên dashboard | Relay và LED đổi, dashboard báo đã nhận ACK |
| Gõ `X` vào Serial, chờ, rồi gõ `N` | Thiết bị Offline, sau đó kết nối lại và gửi bù |
| Gõ `Q` vào Serial | Xem số bản ghi đang chờ gửi |
| Đổi `SLEEP_MODE` thành `1` | Serial hiện `[SLEEP]` và `[WAKE]` theo chu kỳ |

## Kết quả

| Chỉ tiêu | Kết quả |
|---|---|
| Tuổi thọ pin 2000 mAh (thức 5 s mỗi 15 phút) | 134 ngày; 107 ngày nếu chỉ dùng được 80% dung lượng |
| Sai số dự báo thời điểm tưới (đất ≤ 60%) | Trung bình 24,9 s |
| Chu kỳ gửi dữ liệu | Trung bình 10,3 s theo đồng hồ ESP32 |
| Độ trễ lệnh | Trung bình 550 ms, 20/20 lệnh có ACK |

Tuổi thọ pin là **kết quả tính từ datasheet** cho cấu hình đề xuất, không phải cấu hình demo. Cách tính, giả định và so sánh chu kỳ 1/5/15 phút: [docs/SV3_Nang_luong_va_do_dac.md](docs/SV3_Nang_luong_va_do_dac.md).

Tính lại số liệu:

```bash
python3 tools/sv3_analysis.py
```

## Giới hạn

- Chu kỳ ngủ được **mô phỏng bằng `delay()`** trên Wokwi. Code deep sleep thật có sẵn (`SLEEP_MODE = 0`) nhưng chưa kiểm chứng trên phần cứng.
- Dữ liệu gửi dạng JSON. Payload 10 byte mới có thiết kế trong hợp đồng, chưa triển khai.
- Broker công cộng không có xác thực và mã hóa, chỉ phù hợp để demo.

## Phân công

| Vai trò | Phụ trách |
|---|---|
| SV1 – Lê Chí Bảo | Firmware |
| SV2 – Trịnh Long Nhật | Backend, dashboard |
| SV3 – Huỳnh Trịnh Ý (trưởng nhóm) | Năng lượng, đo đạc, video, tích hợp, tài liệu |
| SV4 – Nguyễn Tuấn Minh | Hợp đồng giao tiếp, sơ đồ mạch |

## Tài liệu

- [Hợp đồng giao tiếp MQTT, JSON, GPIO](docs/CONTRACT.md)
- [Năng lượng, dự báo tưới và đo đạc](docs/SV3_Nang_luong_va_do_dac.md)
- [Hướng dẫn firmware (SV1)](docs/N02_Huong_dan_ban_giao_firmware_SV1.docx)
- [Báo cáo backend và dashboard (SV2)](docs/N02_Bao_cao_Backend_Dashboard_SV2.docx)
- [Sơ đồ nối dây](docs/schematic.png)
- [Ảnh minh chứng kiểm thử](docs/evidence/)
