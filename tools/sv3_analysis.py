"""Phân tích SV3 - CE339 N02: năng lượng, dự báo tưới, chu kỳ gửi, độ trễ lệnh.

Chạy từ thư mục gốc của repo (chỉ dùng thư viện chuẩn):
    python3 tools/sv3_analysis.py

Đọc:  data/irrigation.csv, data/irrigation_2026-12-30.csv, data/m7_rtt.csv
Ghi:  data/energy_table.csv, data/forecast_error.csv
"""
import csv
import statistics as st
from datetime import datetime
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"

# --- Dòng tiêu thụ lấy từ datasheet (mA) -----------------------------------
I_CPU = 68.0      # ESP32, CPU 240 MHz 2 nhân, Wi-Fi tắt (cận trên)
I_RX = 100.0      # ESP32, Wi-Fi RX (cận trên)
I_TX = 240.0      # ESP32, Wi-Fi TX 802.11b 1 Mbps, +19.5 dBm (đỉnh)
I_SLEEP = 0.010   # ESP32, deep sleep: RTC timer + RTC memory
I_DHT_ON = 1.5    # DHT22 khi đo (cận trên)
I_DHT_IDLE = 0.050  # DHT22 khi chờ (cận trên)
I_POT = 0.33      # Biến trở 10 kOhm ở 3.3 V, chỉ cấp nguồn khi thức

# --- Giả định của nhóm ------------------------------------------------------
CAPACITY = 2000.0  # mAh
TARGET_DAYS = 90   # 3 tháng
USABLE = 0.8       # Trường hợp thận trọng: chỉ dùng được 80% dung lượng
T_BOOT, T_CONNECT, T_TX = 1.0, 2.0, 0.2  # giây: khởi động+đo, kết nối, phát
PROFILES = [       # (tên, tổng thời gian thức - giây)
    ("Demo (thuc 30 s)", 30.0),
    ("Giu cua so lenh 5 s (thuc 8.2 s)", 8.2),
    ("De xuat (thuc 5 s)", 5.0),
]
PERIODS = [60, 300, 900]

SOIL_LOW, SOIL_HIGH = 30.0, 60.0
WINDOW = 5  # số mẫu gần nhất dùng để hồi quy


def average_current(awake, period):
    """Dòng trung bình (mA) của một chu kỳ thức - ngủ."""
    wait = awake - T_BOOT - T_CONNECT - T_TX  # nghe lệnh, Wi-Fi RX
    q_awake = (I_CPU * T_BOOT + I_RX * (T_CONNECT + wait) + I_TX * T_TX
               + (I_DHT_ON + I_POT) * awake)
    q_sleep = (I_SLEEP + I_DHT_IDLE) * (period - awake)
    return (q_awake + q_sleep) / period


def days(current, capacity=CAPACITY):
    return capacity / current / 24


def energy():
    rows = []
    for name, awake in PROFILES:
        for period in PERIODS:
            i = average_current(awake, period)
            rows.append([name, awake, period, round(100 * awake / period, 2),
                         round(i, 3), round(days(i), 1),
                         round(days(i, CAPACITY * USABLE), 1),
                         "DAT" if days(i, CAPACITY * USABLE) >= TARGET_DAYS else "KHONG"])
    head = ["cau_hinh", "thuc_s", "chu_ky_s", "duty_pct", "I_tb_mA",
            "ngay_100pct_pin", "ngay_80pct_pin", "dat_90_ngay_voi_80pct"]
    write("energy_table.csv", head, rows)
    print("\n== NĂNG LƯỢNG ==")
    show(head, rows)
    for cap, label in ((CAPACITY, "100%"), (CAPACITY * USABLE, "80%")):
        limit = cap / (TARGET_DAYS * 24)
        awake = T_BOOT + T_CONNECT + T_TX
        while average_current(awake + 0.01, 900) <= limit:
            awake += 0.01
        print(f"Pin {label}: cần I_tb <= {limit:.3f} mA; chu kỳ 15 phút -> thức tối đa {awake:.1f} s")
    i = average_current(5.0, 900) + I_POT * 895 / 900
    print(f"Đề xuất 15 phút nhưng KHÔNG ngắt nguồn biến trở khi ngủ: {i:.3f} mA, "
          f"{days(i):.0f} ngày (100%), {days(i, CAPACITY * USABLE):.0f} ngày (80%)")


def load(name):
    """Đọc CSV, bỏ tin mẫu không có seq, tách phiên theo lần seq bắt đầu lại."""
    sessions, prev = [], None
    with open(DATA / name, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if not r["seq"]:
                continue
            rec = dict(rx=datetime.fromisoformat(r["received_at_utc"]).timestamp(),
                       ts=int(r["ts_device_ms"]) / 1000, soil=float(r["soil"]),
                       pump=int(r["pump"]), count=int(r["count"]),
                       mode=r["mode"], seq=int(r["seq"]))
            if prev is None or rec["seq"] <= prev:
                sessions.append([])
            sessions[-1].append(rec)
            prev = rec["seq"]
    return sessions


def period_stats(name, sessions):
    """Chu kỳ gửi. Chỉ xét phiên >= 10 bản ghi (chạy liên tục)."""
    print(f"\n== CHU KỲ GỬI: {name} ==")
    gaps = []
    for s in (x for x in sessions if len(x) >= 10):
        lost = s[-1]["seq"] - s[0]["seq"] + 1 - len(s)
        real = (s[-1]["rx"] - s[0]["rx"]) / (s[-1]["seq"] - s[0]["seq"])
        for a, b in zip(s, s[1:]):
            d = b["ts"] - a["ts"]
            if b["seq"] != a["seq"] + 1:
                continue
            if 0 < d < 60:
                gaps.append(d)
            else:
                print(f"  Bỏ qua bước nhảy đồng hồ (đồng bộ NTP): seq {a['seq']}->{b['seq']}, {d:.0f} s")
        print(f"  Phiên {len(s)} bản ghi: mất {lost}; giờ thực TB {real:.1f} s/bản ghi")
    print(f"  Đồng hồ ESP32: n={len(gaps)} TB={st.mean(gaps):.2f} s, trung vị={st.median(gaps):.2f}, "
          f"min={min(gaps):.2f}, max={max(gaps):.2f}")
    return gaps


def pump_check(name, sessions):
    recs = [r for s in sessions for r in s if r["mode"] == "AUTO"]
    print(f"\n== KIỂM TRA TRỄ TỪ (AUTO): {name} ==")
    print(f"  Bản ghi: {len(recs)}; <30%: {sum(r['soil'] < SOIL_LOW for r in recs)}, "
          f"30-60%: {sum(SOIL_LOW <= r['soil'] <= SOIL_HIGH for r in recs)}, "
          f">60%: {sum(r['soil'] > SOIL_HIGH for r in recs)}")
    for r in recs:
        if (r["soil"] < SOIL_LOW and not r["pump"]) or (r["soil"] > SOIL_HIGH and r["pump"]):
            print(f"  Khác luật ngưỡng: seq={r['seq']} soil={r['soil']} pump={r['pump']} count={r['count']}")


def fit(points):
    """Bình phương tối thiểu: soil = a + b * t."""
    mt, ms = st.mean(p[0] for p in points), st.mean(p[1] for p in points)
    den = sum((t - mt) ** 2 for t, _ in points)
    b = sum((t - mt) * (s - ms) for t, s in points) / den
    return ms - b * mt, b


def forecast(sessions):
    """Dự báo lúc đất xuống 30% ở phiên đất khô dần, so với lần bơm bật thật."""
    s = sessions[-1]
    on = next(i for i, r in enumerate(s) if r["pump"])
    t_on, rows = s[on]["ts"], []
    for k in range(WINDOW - 1, on):
        a, b = fit([(r["ts"] - t_on, r["soil"]) for r in s[k - WINDOW + 1:k + 1]])
        lead = t_on - s[k]["ts"]
        if b >= 0:
            continue
        err = (SOIL_LOW - a) / b
        rows.append([s[k]["seq"], s[k]["soil"], round(b * 60, 2), round(lead, 1),
                     round(lead + err, 1), round(err, 1), round(100 * abs(err) / lead, 1)])
    head = ["seq", "soil_pct", "toc_do_pct_moi_phut", "con_lai_thuc_s",
            "con_lai_du_bao_s", "sai_so_s", "sai_so_pct"]
    write("forecast_error.csv", head, rows)
    print(f"\n== DỰ BÁO TƯỚI (hồi quy {WINDOW} mẫu gần nhất) ==")
    show(head, rows)
    print(f"  Bơm bật giữa seq {s[on-1]['seq']} và {s[on]['seq']} "
          f"(độ phân giải {s[on]['ts'] - s[on-1]['ts']:.0f} s); lấy mốc seq {s[on]['seq']}.")
    for label, sel in (("Tất cả", rows), ("Khi đất <= 60%", [r for r in rows if r[1] <= SOIL_HIGH])):
        e = [r[5] for r in sel]
        print(f"  {label}: n={len(e)} MAE={st.mean(map(abs, e)):.1f} s, "
              f"RMSE={st.mean(x * x for x in e) ** .5:.1f} s, sai số TB={st.mean(e):+.1f} s, "
              f"max|e|={max(map(abs, e)):.1f} s, MAPE={st.mean(r[6] for r in sel):.1f}%")


def latency():
    with open(DATA / "m7_rtt.csv", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    v = sorted(float(r["rtt_ms"]) for r in rows if r["result"] == "ACK")
    p95 = v[round(0.95 * (len(v) - 1))]
    print(f"\n== ĐỘ TRỄ LỆNH (cmd -> ACK) ==\n  {len(v)}/{len(rows)} ACK; TB={st.mean(v):.1f} ms, "
          f"trung vị={st.median(v):.1f}, p95={p95:.1f}, min={v[0]:.1f}, max={v[-1]:.1f}, "
          f"SD={st.pstdev(v):.1f}")


def write(name, head, rows):
    with open(DATA / name, "w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows([head, *rows])


def show(head, rows):
    print("  " + " | ".join(head))
    for r in rows:
        print("  " + " | ".join(map(str, r)))


if __name__ == "__main__":
    energy()
    for name in ("irrigation.csv", "irrigation_2026-12-30.csv"):
        sessions = load(name)
        period_stats(name, sessions)
        pump_check(name, sessions)
    forecast(sessions)
    latency()
