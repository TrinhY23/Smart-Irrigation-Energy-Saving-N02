# Hợp Đồng Giao Tiếp Hệ Thống (Interface Contract) — Đề Tài E4

**Đề tài:** Tưới cây tự động tiết kiệm năng lượng (Smart Irrigation)
**Môn học:** CE339
**Bo mạch mục tiêu:** ESP32 DevKit v1 (`esp32doit-devkit-v1`, Arduino framework, Wokwi)
**Phạm vi áp dụng:** Đồng bộ giữa **SV1 (Firmware)**, **SV2 (Backend/Dashboard)**, **SV3 (Mạch Wokwi/Năng lượng/Đo đạc)** và **SV4 (Hợp đồng/Tài liệu)**.

---

## 1. Thông tin MQTT Broker & Định danh nhóm

| Tham số                                | Giá trị                              | Ghi chú                                                         |
| :------------------------------------- | :----------------------------------- | :-------------------------------------------------------------- |
| **Mã nhóm**                            | `N02`                                | Dùng đồng bộ trong toàn bộ topic MQTT, Firmware và Dashboard    |
| **Broker công cộng**                   | `broker.hivemq.com`                  | Dự phòng: `broker.emqx.io` hoặc `test.mosquitto.org`            |
| **Port TCP (ESP32 / MQTT)**            | `1883`                               | Dùng cho `PubSubClient` / `AsyncMqttClient` và backend Python   |
| **Port WebSocket (nếu Dashboard cần)** | `8000` (path `/mqtt`)                | Dùng nếu Dashboard kết nối trực tiếp từ trình duyệt             |
| **Client ID**                          | `ce339_N02_esp32` / `ce339_N02_dash` | Tránh trùng lặp trên broker công cộng                           |
| **QoS mặc định**                       | `0` (hoặc `1` cho `cmd`)             | Không giữ `retain` cho `data`; có thể bật `retain` cho `status` |

---

## 2. Cây Topic MQTT

Mọi topic đều bắt đầu bằng `ce339/N02/` để không xung đột với các nhóm khác trên broker công cộng:

| Topic              | Chiều truyền                | Mục đích                                                                                     |
| :----------------- | :-------------------------- | :------------------------------------------------------------------------------------------- |
| `ce339/N02/data`   | ESP32 → Backend / Dashboard | Gửi dữ liệu cảm biến, trạng thái bơm và bộ đếm số lần tưới                                   |
| `ce339/N02/cmd`    | Dashboard / Backend → ESP32 | Gửi lệnh điều khiển bơm từ xa (bật/tắt hoặc đổi chế độ)                                      |
| `ce339/N02/status` | ESP32 → Backend / Dashboard | Báo trạng thái thiết bị (`online`/`offline`) hoặc xác nhận lệnh (tùy chọn, hỗ trợ đo độ trễ) |

---

## 3. Định dạng JSON & Tin mẫu (dùng cho MQTT)

### 3.1. Topic `ce339/N02/data` (ESP32 publish)

#### Đặc tả các trường JSON

| Trường  | Kiểu dữ liệu           | Đơn vị / Giá trị       | Mô tả                                                         |
| :------ | :--------------------- | :--------------------- | :------------------------------------------------------------ |
| `soil`  | `number` (float)       | `%` (`0.0` – `100.0`)  | Độ ẩm đất đã hiệu chuẩn từ biến trở                           |
| `temp`  | `number` (float)       | `°C`                   | Nhiệt độ không khí từ DHT22                                   |
| `hum`   | `number` (float)       | `%` (`0.0` – `100.0`)  | Độ ẩm không khí từ DHT22                                      |
| `pump`  | `integer` (`0` \| `1`) | `0`: Tắt, `1`: Bật     | Trạng thái hiện tại của Relay/Bơm                             |
| `count` | `integer`              | Lần (`>= 0`)           | Tổng số lần bơm đã kích hoạt (lưu trong RTC memory)           |
| `mode`  | `string` _(tùy chọn)_  | `"AUTO"` \| `"MANUAL"` | Chế độ vận hành hiện tại của hệ thống                         |
| `seq`   | `integer` _(tùy chọn)_ | `>= 1`                 | Số thứ tự gói tin (hỗ trợ kiểm tra mất gói / gửi bù)          |
| `ts`    | `integer`              | ms                     | Thời điểm đo/gửi dữ liệu (ví dụ `1765169270000`, đồng bộ NTP) |

#### Tin mẫu để SV2 test bằng MQTT

- **Mẫu 1 — Đất khô, bơm tự bật:**

```json
{
  "soil": 25.4,
  "temp": 31.2,
  "hum": 64.5,
  "pump": 1,
  "count": 1,
  "mode": "AUTO",
  "ts": 1765169270000
}
```

- **Mẫu 2 — Đất đủ ẩm, bơm tắt:**

```json
{
  "soil": 68.0,
  "temp": 29.8,
  "hum": 70.1,
  "pump": 0,
  "count": 1,
  "mode": "AUTO",
  "ts": 1765169285000
}
```

- **Mẫu 3 — Điều khiển thủ công từ Dashboard:**

```json
{
  "soil": 45.2,
  "temp": 30.5,
  "hum": 66.0,
  "pump": 1,
  "count": 2,
  "mode": "MANUAL",
  "ts": 1765169300000
}
```

---

### 3.2. Topic `ce339/N02/cmd` (Dashboard / MQTT publish xuống ESP32)

#### Đặc tả các trường JSON

| Trường | Kiểu dữ liệu          | Giá trị hợp lệ         | Mô tả                                                                                       |
| :----- | :-------------------- | :--------------------- | :------------------------------------------------------------------------------------------ |
| `pump` | `integer`             | `0` \| `1`             | `1`: Bật bơm, `0`: Tắt bơm                                                                  |
| `mode` | `string` _(tùy chọn)_ | `"AUTO"` \| `"MANUAL"` | Nếu gửi `pump`, có thể chuyển sang `"MANUAL"` hoặc gửi `{"mode": "AUTO"}` để trả về tự động |
| `ts`   | `integer`             | ms                     | Thời điểm phát lệnh từ Dashboard/MQTT (dùng để đo độ trễ lệnh `cmd` → `status`/`ack`)       |

#### Tin mẫu để SV1 & SV2 test bằng MQTT

- **Bật bơm từ xa:**

```json
{ "pump": 1, "mode": "MANUAL", "ts": 1765169310000 }
```

- **Tắt bơm từ xa:**

```json
{ "pump": 0, "mode": "MANUAL", "ts": 1765169325000 }
```

- **Trả về chế độ tự động (tưới theo ngưỡng):**

```json
{ "mode": "AUTO", "ts": 1765169340000 }
```

---

### 3.3. Topic `ce339/N02/status` (ESP32 publish)

Dùng để báo trạng thái kết nối của thiết bị (`online`/`offline` qua LWT) hoặc xác nhận ngay sau khi ESP32 nhận và thực thi lệnh từ `ce339/N02/cmd` (hỗ trợ SV1 đo độ trễ lệnh).

#### Đặc tả các trường JSON

| Trường      | Kiểu dữ liệu           | Giá trị hợp lệ                       | Mô tả                                                                 |
| :---------- | :--------------------- | :----------------------------------- | :-------------------------------------------------------------------- |
| `state`     | `string`               | `"online"` \| `"offline"` \| `"ack"` | Trạng thái kết nối hoặc xác nhận đã thực thi lệnh                     |
| `pump`      | `integer` _(tùy chọn)_ | `0` \| `1`                           | Trạng thái bơm sau khi thực thi lệnh (dùng khi `state` là `"ack"`)    |
| `mode`      | `string` _(tùy chọn)_  | `"AUTO"` \| `"MANUAL"`               | Chế độ hiện tại sau khi thực thi lệnh (dùng khi `state` là `"ack"`)   |
| `uptime_ms` | `integer` _(tùy chọn)_ | `>= 0`                               | Thời gian chạy từ lúc khởi động (`millis()`), hỗ trợ đối chiếu/đo trễ |

#### Tin mẫu để SV1 & SV2 test bằng MQTT

- **Thiết bị vừa kết nối MQTT (`retain = true`):**

```json
{ "state": "online" }
```

- **Thiết bị mất kết nối đột ngột (Last Will & Testament — `retain = true`):**

```json
{ "state": "offline" }
```

- **Xác nhận đã thực thi lệnh điều khiển từ `cmd`:**

```json
{ "state": "ack", "pump": 1, "mode": "MANUAL" }
```

---

### 3.4. Quy ước Payload mở rộng $\le 12$ byte _(cho mục tiêu 8–9 điểm)_

Nếu nhóm triển khai phần mở rộng thiết kế payload $\le 12$ byte (thay cho JSON dài) trên topic `ce339/N02/data_bin` (hoặc chuyển đổi tại backend), sử dụng cấu trúc nhị phân **10 byte** (`little-endian`):

| Offset | Kích thước | Trường     | Kiểu       | Quy đổi                                                         |
| :----- | :--------- | :--------- | :--------- | :-------------------------------------------------------------- |
| `0..1` | 2 byte     | `soil_x10` | `uint16_t` | `soil (%) * 10` (VD: `254` = `25.4%`)                           |
| `2..3` | 2 byte     | `temp_x10` | `int16_t`  | `temp (°C) * 10` (VD: `312` = `31.2°C`)                         |
| `4..5` | 2 byte     | `hum_x10`  | `uint16_t` | `hum (%) * 10` (VD: `645` = `64.5%`)                            |
| `6`    | 1 byte     | `flags`    | `uint8_t`  | Bit 0: `pump` (`0`/`1`), Bit 1: `mode` (`0`: AUTO, `1`: MANUAL) |
| `7..8` | 2 byte     | `count`    | `uint16_t` | Số lần tưới                                                     |
| `9`    | 1 byte     | `seq`      | `uint8_t`  | Số thứ tự gói (`0–255`)                                         |

> **Tổng kích thước:** `10 byte` ($\le 12$ byte). Mức **Bắt buộc** vẫn ưu tiên dùng JSON ở mục 3.1 để chạy đầu–cuối ổn định trước.

---

## 4. Bảng chân GPIO (khớp với `diagram.json` trên Wokwi)

| Linh kiện                                 | Chân ESP32 | Hướng / Chế độ            | Mức kích hoạt & Lưu ý kỹ thuật                                                                                                     |
| :---------------------------------------- | :--------- | :------------------------ | :--------------------------------------------------------------------------------------------------------------------------------- |
| **Biến trở** (giả lập cảm biến độ ẩm đất) | `GPIO34`   | Analog Input (`ADC1_CH6`) | **Bắt buộc dùng ADC1** (`32–36, 39`), không dùng ADC2 vì ADC2 xung đột khi bật Wi-Fi. Giá trị raw `0–4095` hiệu chuẩn ra `0–100%`. |
| **DHT22** (Nhiệt độ & Độ ẩm KK)           | `GPIO4`    | Digital I/O               | Chân `SDA/DATA` của DHT22. Cấp nguồn `3V3` và `GND`.                                                                               |
| **Relay** (Điều khiển bơm)                | `GPIO26`   | Digital Output            | **Active HIGH**: `HIGH` = đóng relay (bơm bật), `LOW` = nhả relay (bơm tắt).                                                       |
| **LED** (Báo trạng thái tưới)             | `GPIO27`   | Digital Output            | Nối qua điện trở `220Ω` xuống `GND`. `HIGH` = sáng (đang bơm / báo trạng thái), `LOW` = tắt.                                       |
| **Nút nhấn** (Tưới/tắt tay tại chỗ)       | `GPIO18`   | `INPUT_PULLUP`            | Một chân nối `GPIO18`, chân kia nối `GND`. **Nhấn = `LOW`**, nhả = `HIGH`. Firmware phải chống dội phím (debounce ~50 ms).         |

> **Lưu ý chân ESP32:** Không sử dụng `GPIO6–GPIO11` (nối flash nội), hạn chế `GPIO0, GPIO2, GPIO12, GPIO15` cho các ngoại vi dễ làm sai trạng thái boot.

---

## 5. Thông số vận hành & Luật điều khiển

### 5.1. Luật tưới trễ từ (Hysteresis)

Tránh tình trạng bơm bật/tắt liên tục quanh 1 ngưỡng duy nhất:

| Tham số                        | Giá trị mặc định      | Hành vi                                                                                                   |
| :----------------------------- | :-------------------- | :-------------------------------------------------------------------------------------------------------- |
| **Ngưỡng thấp (`SOIL_LOW`)**   | `30.0 %`              | Khi ở chế độ `AUTO`, nếu `soil < 30.0%` và bơm đang tắt → **Bật bơm** (`pump = 1`), tăng `count` lên `1`. |
| **Ngưỡng cao (`SOIL_HIGH`)**   | `60.0 %`              | Khi ở chế độ `AUTO`, nếu `soil > 60.0%` và bơm đang bật → **Tắt bơm** (`pump = 0`).                       |
| **Vùng trễ (`30.0% – 60.0%`)** | Giữ nguyên trạng thái | Nếu bơm đang bật thì tiếp tục tưới đến khi `> 60%`; nếu đang tắt thì giữ tắt đến khi `< 30%`.             |

### 5.2. Chu kỳ thức – đo – gửi – ngủ (Deep Sleep / Mô phỏng)

| Chế độ                         | Chu kỳ (`SLEEP_SEC`)                              | Mục đích sử dụng                                                                              |
| :----------------------------- | :------------------------------------------------ | :-------------------------------------------------------------------------------------------- |
| **Test / Demo đầu–cuối**       | `10 giây` (hoặc `15 giây`)                        | Dùng khi chạy Wokwi test với Dashboard và quay video 3–5 phút.                                |
| **Vận hành / Tính năng lượng** | `300 giây` (`5 phút`) hoặc `900 giây` (`15 phút`) | Dùng cho bảng tính năng lượng của SV3 nhằm chứng minh pin `2000 mAh` chạy được $\ge 3$ tháng. |

> **Ghi chú Wokwi:** Nếu `esp_deep_sleep_start()` / `RTC_DATA_ATTR` không giữ được trạng thái hoặc hoạt động không ổn định trên Wokwi, SV1 mô phỏng chu kỳ ngủ bằng `delay()` và báo lại cho SV4 ghi rõ trong báo cáo theo đúng hướng dẫn đề bài.

---

## 6. Checklist kiểm tra nhanh với MQTT

1. **SV2 (Backend/Dashboard):** Mở MQTT, kết nối `broker.hivemq.com:1883`, publish các tin mẫu ở mục `3.1` vào `ce339/N02/data` → kiểm tra Backend ghi được file CSV có timestamp và Dashboard hiển thị đủ `soil`, `temp`, `hum`, `pump`, `count`.
2. **SV1 (Firmware):** Subscribe `ce339/N02/data` trên MQTT để kiểm tra JSON ESP32 gửi lên đúng tên trường; publish tin mẫu mục `3.2` vào `ce339/N02/cmd` → kiểm tra Relay/LED trên Wokwi đổi trạng thái và đo độ trễ lệnh.
