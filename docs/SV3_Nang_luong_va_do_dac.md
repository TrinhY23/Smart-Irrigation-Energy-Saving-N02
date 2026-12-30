# SV3 – Năng lượng, dự báo tưới và đo đạc

Tính lại toàn bộ số liệu bằng lệnh sau, chạy từ thư mục gốc của repo:

```bash
python3 tools/sv3_analysis.py
```

Bảng gốc: [`data/energy_table.csv`](../data/energy_table.csv), [`data/forecast_error.csv`](../data/forecast_error.csv).

## Kết quả chính

| Chỉ tiêu | Kết quả |
|---|---|
| Pin 2000 mAh chạy ≥ 3 tháng | **Đạt trên tính toán**: 134 ngày, hoặc 107 ngày nếu chỉ dùng được 80% dung lượng (thức 5 s mỗi 15 phút) |
| Sai số dự báo thời điểm tưới | MAE **24,9 s** khi đất ≤ 60%; từ 1,2 đến 6,4 s trong 5 lần dự báo cuối |
| Bơm không bật/tắt liên tục | **Đạt**: đất giảm từ 57,8% xuống 31,5%, bơm không đổi trạng thái; chỉ bật một lần khi dưới 30% |
| Chu kỳ gửi | Trung bình **10,3 s** theo đồng hồ ESP32 (danh định 10 s) |
| Độ trễ lệnh (gửi lệnh → nhận ACK) | Trung bình **550 ms**, p95 577 ms, 20/20 lệnh có ACK |

## 1. Năng lượng và tuổi thọ pin

### 1.1. Số liệu từ datasheet

| Thành phần | Dòng dùng để tính | Nguồn |
|---|---|---|
| ESP32, CPU 240 MHz, Wi-Fi tắt | 68 mA (khoảng 30–68) | ESP32 Datasheet v5.3, bảng 4-2 |
| ESP32, Wi-Fi nhận | 100 mA (khoảng 95–100) | ESP32 Datasheet v5.3, bảng 5-4 |
| ESP32, Wi-Fi phát 802.11b 1 Mbps | 240 mA | ESP32 Datasheet v5.3, bảng 5-4 |
| ESP32, deep sleep (RTC timer + RTC memory) | 10 µA | ESP32 Datasheet v5.3, bảng 4-2 |
| DHT22 khi đo / khi chờ | 1,5 mA / 50 µA | DHT22 Datasheet (Aosong), mục đặc tính điện |
| Biến trở 10 kΩ ở 3,3 V | 0,33 mA | Định luật Ohm: 3,3 V / 10 kΩ |

Khi datasheet cho một khoảng giá trị, bảng dùng **cận trên** để kết quả thiên về an toàn.

### 1.2. Mô hình một chu kỳ

| Pha | Thời gian (giả định) | Dòng ESP32 |
|---|---|---|
| Khởi động, đọc cảm biến | 1,0 s | 68 mA |
| Kết nối Wi-Fi và MQTT | 2,0 s | 100 mA |
| Phát dữ liệu | 0,2 s | 240 mA |
| Nghe lệnh | phần thời gian thức còn lại | 100 mA |
| Ngủ sâu | phần còn lại của chu kỳ | 0,010 mA |

Khi thức cộng thêm 1,83 mA (DHT22 và biến trở); khi ngủ cộng thêm 0,050 mA (DHT22 chờ).

```
I_tb  = Σ(I_pha × t_pha) / T_chu_kỳ
Số ngày = Dung lượng pin (mAh) / I_tb (mA) / 24
```

Ví dụ với cấu hình thức 5 s, chu kỳ 900 s:

```
Q_thức = 68×1 + 100×(2 + 1,8) + 240×0,2 + 1,83×5 = 505,15 mA·s
Q_ngủ  = 0,060 × 895                             =  53,70 mA·s
I_tb   = (505,15 + 53,70) / 900                  =   0,621 mA
Số ngày = 2000 / 0,621 / 24                      ≈ 134 ngày
```

### 1.3. So sánh chu kỳ 1 / 5 / 15 phút

Mỗi ô ghi: dòng trung bình → số ngày với 100% dung lượng (số ngày với 80%).

| Thời gian thức | 1 phút | 5 phút | 15 phút |
|---|---|---|---|
| 30 s (firmware demo) | 50,88 mA → 1,6 (1,3) | 10,22 mA → 8,2 (6,5) | 3,45 mA → 24,2 (19,3) |
| 8,2 s (giữ cửa sổ nhận lệnh 5 s) | 13,90 mA → 6,0 (4,8) | 2,83 mA → 29,5 (23,6) | 0,98 mA → 84,8 (67,8) |
| **5 s (đề xuất)** | 8,47 mA → 9,8 (7,9) | 1,74 mA → 47,8 (38,3) | **0,62 mA → 134,2 (107,4)** |

- Trong các cấu hình đã tính, chỉ **thức 5 s, chu kỳ 15 phút** đạt mục tiêu 90 ngày.
- Để đạt 90 ngày ở chu kỳ 15 phút, thời gian thức tối đa là 7,7 s (100% dung lượng) hoặc 6,0 s (80%).
- Năng lượng chủ yếu tiêu hao khi thức, nên rút ngắn thời gian thức và kéo dài chu kỳ hiệu quả hơn giảm dòng ngủ.

### 1.4. Điều kiện và giới hạn

- Đây là **kết quả tính toán**, không phải dòng đo được. Wokwi không đo dòng tiêu thụ.
- Firmware trong repo **chưa** chạy cấu hình đề xuất: bản demo thức ít nhất 30 s (`ACTIVE_MIN_MS = 30000`) và ngủ mô phỏng bằng `delay()`. Muốn dùng thật cần rút ngắn `ACTIVE_MIN_MS`, `CMD_WINDOW_MS`, chuyển sang `SLEEP_MODE = 0` và kiểm chứng trên phần cứng.
- Biến trở phải được **ngắt nguồn khi ngủ**, ví dụ cấp nguồn qua một chân GPIO. Mạch hiện tại nối thẳng 3V3; nếu giữ nguyên, tuổi thọ giảm còn 88 ngày (70 ngày với 80% dung lượng), không đạt.
- Pin chỉ nuôi nút cảm biến. Bơm, relay và LED dùng nguồn riêng.
- Chưa tính IC ổn áp và mạch USB trên board DevKit. Các mạch này có thể tiêu thụ cỡ mA ngay cả khi ESP32 ngủ, nên sản phẩm thật cần module ESP32 rời và ổn áp có dòng tĩnh thấp.
- Chưa tính trường hợp mất mạng phải thử kết nối lại, và lượng pin tự xả.

## 2. Dự báo thời điểm tưới

**Dữ liệu:** phiên cuối trong [`data/irrigation_2026-12-30.csv`](../data/irrigation_2026-12-30.csv), 20 bản ghi, đất giảm từ 79,7% xuống 29,6%. Quá trình khô được **mô phỏng bằng cách vặn biến trở từ từ**, không phải đất thật.

**Phương pháp:** tại mỗi bản ghi, hồi quy tuyến tính trên 5 mẫu gần nhất, kéo dài đường thẳng đến ngưỡng 30%, rồi so với bản ghi đầu tiên có bơm bật (seq 20). Thời gian tính theo đồng hồ ESP32.

| seq | Độ ẩm đất | Còn lại thực tế | Còn lại dự báo | Sai số |
|---|---|---|---|---|
| 12 | 57,8% | 84 s | 212,9 s | +128,9 s |
| 13 | 54,8% | 74 s | 113,2 s | +39,2 s |
| 14 | 51,8% | 64 s | 75,8 s | +11,8 s |
| 15 | 47,4% | 54 s | 55,2 s | +1,2 s |
| 16 | 43,0% | 42 s | 37,2 s | −4,8 s |
| 17 | 39,6% | 32 s | 25,6 s | −6,4 s |
| 18 | 37,7% | 22 s | 20,0 s | −2,0 s |
| 19 | 31,5% | 12 s | 7,2 s | −4,8 s |

| Phạm vi | Số lần dự báo | MAE | RMSE |
|---|---|---|---|
| Khi đất ≤ 60% | 8 | 24,9 s | 47,9 s |
| Toàn bộ, kể cả lúc đất còn ướt | 15 | 61,6 s | 119,2 s |

**Nhận xét**

- Sai số lớn ở đầu phiên và quanh seq 8–12, vì biến trở đứng yên ở 63,3% trong ba bản ghi. Độ dốc trong cửa sổ hồi quy bị kéo xuống nên dự báo muộn hơn thực tế.
- Khi đất giảm đều trở lại, sai số còn dưới 7 s.
- Thời điểm bơm bật chỉ biết chính xác đến khoảng 12 s (giữa seq 19 và 20), nên các sai số nhỏ hơn mức này không nên diễn giải quá chi tiết.
- Mới có một phiên đo, chưa đủ để kết luận cho điều kiện thực tế.

## 3. Kiểm thử bơm và trễ từ

| Dữ liệu | Bản ghi AUTO | Đất < 30% | 30–60% | > 60% | Khác luật ngưỡng |
|---|---|---|---|---|---|
| 16/12/2026 | 82 | 10 | 16 | 56 | 1 |
| 30/12/2026 | 73 | 7 | 11 | 55 | 0 |

Trường hợp khác luật ngày 16/12 (seq 23, đất 18,2%, bơm tắt) phù hợp với **khóa an toàn**: trước đó bơm đã chạy quá 60 s nên firmware tắt bơm và khóa AUTO đến khi đất vượt 60%.

## 4. Chu kỳ gửi

Chỉ tính các phiên chạy liên tục có từ 10 bản ghi trở lên.

| Dữ liệu | Khoảng cách theo đồng hồ ESP32 | Theo giờ thực | Bản ghi mất |
|---|---|---|---|
| 16/12/2026 | TB 11,02 s, trung vị 10,43 s (n = 78) | 26,1–28,8 s | 2 / 85 |
| 30/12/2026 | TB 10,31 s, trung vị 10,00 s (n = 52) | 23,8–42,4 s | 0 / 55 |

- Giờ thực dài hơn vì Wokwi mô phỏng chậm hơn thời gian thực, nhất là khi tab bị ẩn.
- Mỗi ngày có một bước nhảy khoảng 1000 s khi ESP32 đồng bộ lại NTP; hai bước này đã được loại khỏi phép tính.
- 2 bản ghi mất ngày 16/12 phù hợp với việc `data` dùng QoS 0, không bảo đảm giao nhận.

## 5. Độ trễ lệnh

Đo bằng [`tools/m7_rtt.py`](../tools/m7_rtt.py), dữ liệu ở [`data/m7_rtt.csv`](../data/m7_rtt.csv): thời gian từ lúc Python gửi lệnh đến lúc nhận ACK từ ESP32, qua `broker.hivemq.com`.

| Mẫu | Trung bình | Trung vị | p95 | Nhỏ nhất | Lớn nhất | Độ lệch chuẩn |
|---|---|---|---|---|---|---|
| 20/20 có ACK | 550,5 ms | 546,3 ms | 576,5 ms | 515,4 ms | 700,2 ms | 37,7 ms |

Đây là độ trễ khứ hồi của lệnh tắt bơm, đo trên Wokwi với broker công cộng, nên phụ thuộc vào mạng và tốc độ mô phỏng.

## Tài liệu tham khảo

1. Espressif Systems, *ESP32 Series Datasheet*, v5.3. <https://www.espressif.com/sites/default/files/documentation/esp32_datasheet_en.pdf>
2. Aosong Electronics, *DHT22 (AM2302) Datasheet*. <https://www.sparkfun.com/datasheets/Sensors/Temperature/DHT22.pdf>
