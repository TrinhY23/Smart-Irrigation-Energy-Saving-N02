"""Backend cho hệ thống Smart Irrigation - nhóm CE339 N02.

Chạy trong thư mục backend bằng:
    python -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload

Cài thư viện:
    pip install "paho-mqtt>=2.0" "fastapi>=0.110" "uvicorn[standard]>=0.27"

Backend subscribe:
    ce339/N02/data
    ce339/N02/status

Backend publish:
    ce339/N02/cmd
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from mqtt_client import MQTTClient
from data_logger import DataLogger
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# 1. Cấu hình MQTT theo docs/CONTRACT.md của nhóm N02
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
CSV_FILE = BASE_DIR / "data" / "irrigation.csv"
STATIC_DIR = BASE_DIR / "static"

HISTORY_LIMIT = 1000


# ---------------------------------------------------------------------------
# 2. Logging và trạng thái dùng chung giữa MQTT thread và FastAPI
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("smart-irrigation")

state_lock = threading.RLock()
data_logger: Optional[DataLogger] = None
latest_data: Optional[dict] = None
latest_status: Optional[dict] = None
latest_ack: Optional[dict] = None
latest_ack_ms: Optional[int] = None
history: deque[dict] = deque(maxlen=HISTORY_LIMIT)


# ---------------------------------------------------------------------------
# 3. Kiểm tra và chuẩn hóa JSON nhận từ MQTT
# ---------------------------------------------------------------------------
def require_number(payload: dict, key: str) -> float:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Trường '{key}' phải là số.")

    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"Trường '{key}' không được là NaN hoặc vô cực.")
    return number


def require_integer(payload: dict, key: str, minimum: int = 0) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"Trường '{key}' phải là số nguyên >= {minimum}.")
    return value


def parse_data_payload(raw_payload: bytes) -> dict:
    """Kiểm tra JSON data theo mục 3.1 trong CONTRACT.md."""
    decoded = raw_payload.decode("utf-8")
    payload = json.loads(decoded)

    if not isinstance(payload, dict):
        raise ValueError("JSON data phải là một object.")

    soil = require_number(payload, "soil")
    temp = require_number(payload, "temp")
    hum = require_number(payload, "hum")
    pump = require_integer(payload, "pump", minimum=0)
    count = require_integer(payload, "count", minimum=0)
    device_ts = require_integer(payload, "ts", minimum=0)

    if not 0 <= soil <= 100:
        raise ValueError("Độ ẩm đất 'soil' phải nằm trong khoảng 0–100%.")
    if not 0 <= hum <= 100:
        raise ValueError("Độ ẩm không khí 'hum' phải nằm trong khoảng 0–100%.")
    if pump not in (0, 1):
        raise ValueError("Trường 'pump' chỉ nhận 0 hoặc 1.")

    mode = payload.get("mode")
    if mode is not None and mode not in ("AUTO", "MANUAL"):
        raise ValueError("Trường 'mode' chỉ nhận AUTO hoặc MANUAL.")

    seq = payload.get("seq")
    if seq is not None and (
        isinstance(seq, bool) or not isinstance(seq, int) or seq < 1
    ):
        raise ValueError("Trường 'seq' phải là số nguyên >= 1 nếu được cung cấp.")

    received_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")

    return {
        "received_at_utc": received_at,
        "ts_device_ms": device_ts,
        "soil": soil,
        "temp": temp,
        "hum": hum,
        "pump": pump,
        "count": count,
        "mode": mode,
        "seq": seq,
    }


# ---------------------------------------------------------------------------
# 5. Xử lý bản tin MQTT
# ---------------------------------------------------------------------------
def handle_data_message(raw_payload: bytes) -> None:
    global latest_data

    try:
        record = parse_data_payload(raw_payload)
        if data_logger is None:
            raise OSError("CSV logger chưa khởi tạo.")
        data_logger.append(record)

        with state_lock:
            # CSV/history giữ mọi mẫu, kể cả dữ liệu gửi bù.
            if latest_data is None or record["ts_device_ms"] >= latest_data["ts_device_ms"]:
                latest_data = record
            history.append(record)

        logger.info(
            "DATA | soil=%.1f%% temp=%.1f°C hum=%.1f%% pump=%s count=%d",
            record["soil"],
            record["temp"],
            record["hum"],
            "ON" if record["pump"] == 1 else "OFF",
            record["count"],
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, OSError) as error:
        # Bản tin lỗi không được làm dừng MQTT client.
        logger.warning("Bỏ qua data payload không hợp lệ: %s", error)


def handle_status_message(raw_payload: bytes) -> None:
    global latest_status, latest_ack, latest_ack_ms

    try:
        payload = json.loads(raw_payload.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Status JSON phải là một object.")

        state_value = payload.get("state")
        if state_value not in ("online", "offline", "ack"):
            raise ValueError("Trường state phải là online, offline hoặc ack.")

        status_record = {
            **payload,
            "received_at_utc": datetime.now(timezone.utc).isoformat(
                timespec="milliseconds"
            ),
        }
        if state_value == "ack":
            if "pump" in payload and require_integer(payload, "pump") not in (0, 1):
                raise ValueError("ACK pump chỉ nhận 0 hoặc 1.")
            if "mode" in payload and payload["mode"] not in ("AUTO", "MANUAL"):
                raise ValueError("ACK mode không hợp lệ.")
        with state_lock:
            if state_value == "ack":
                latest_ack = status_record
                # Firmware M8 không gửi timestamp thực thi trong ACK.
                # Dùng thời điểm nhận làm mốc gần đúng, không phải RTT.
                latest_ack_ms = int(datetime.fromisoformat(
                    status_record["received_at_utc"]
                ).timestamp() * 1000)
            else:
                latest_status = status_record
                if state_value == "offline":
                    latest_ack = None
                    latest_ack_ms = None

        logger.info("STATUS | %s", status_record)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        logger.warning("Bỏ qua status payload không hợp lệ: %s", error)


def handle_connection_change(connected: bool, error: Optional[str]) -> None:
    global latest_status, latest_ack, latest_ack_ms
    if not connected:
        with state_lock:
            latest_status = None
            latest_ack = None
            latest_ack_ms = None


mqtt_client = MQTTClient(
    on_data_message=handle_data_message,
    on_status_message=handle_status_message,
    on_connection_change=handle_connection_change,
)


@asynccontextmanager
async def lifespan(application: FastAPI):
    global data_logger, latest_data, latest_status, latest_ack, latest_ack_ms
    data_logger = DataLogger(CSV_FILE)
    with state_lock:
        latest_data = None
        latest_status = None
        latest_ack = None
        latest_ack_ms = None
        history.clear()
    try:
        mqtt_client.start()
        yield
    finally:
        mqtt_client.stop()


app = FastAPI(
    title="Smart Irrigation Backend - CE339 N02",
    description=(
        "Backend nhận telemetry qua MQTT, lưu CSV, cung cấp dữ liệu cho Dashboard "
        "và gửi lệnh điều khiển bơm."
    ),
    version="2.1.0",
    lifespan=lifespan,
)


class CommandRequest(BaseModel):
    """Lệnh theo mục 3.2 của docs/CONTRACT.md."""

    pump: Optional[int] = Field(default=None, ge=0, le=1, strict=True)
    mode: Optional[Literal["AUTO", "MANUAL"]] = None

    class Config:
        extra = "forbid"


# Phục vụ HTML, CSS và JavaScript cùng origin với REST API.
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def root():
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/api/health", tags=["General"])
def health() -> dict:
    with state_lock:
        return {
            "api": "ok",
            "mqtt_connected": mqtt_client.is_connected,
            "mqtt_host": mqtt_client.host,
            "mqtt_port": mqtt_client.port,
            "last_error": mqtt_client.last_error,
        }


@app.get("/api/latest", tags=["Monitoring"])
def get_latest() -> dict:
    with state_lock:
        connected = mqtt_client.is_connected
        online = connected and latest_status is not None and latest_status.get("state") == "online"
        data = dict(latest_data) if latest_data is not None else None
        # Giữ schema data tương thích với Dashboard cũ. ACK chỉ thay
        # pump/mode, không thay timestamp hay giá trị cảm biến.
        ack_is_newer = (
            online and latest_ack is not None and latest_ack_ms is not None
            and (data is None or latest_ack_ms >= data["ts_device_ms"])
        )
        if ack_is_newer:
            if data is None:
                data = {}
            for key in ("pump", "mode"):
                if key in latest_ack:
                    data[key] = latest_ack[key]
        return {
            "mqtt_connected": connected,
            "device_online": online,
            "device_status": latest_status if connected else None,
            "last_ack": latest_ack if connected else None,
            "data": data,
        }


@app.get("/api/history", tags=["Monitoring"])
def get_history(
    limit: int = Query(default=100, ge=1, le=HISTORY_LIMIT),
) -> dict:
    with state_lock:
        records = list(history)[-limit:]

    return {"count": len(records), "items": records}


@app.get("/api/csv", tags=["Monitoring"])
def get_csv_location() -> dict:
    """Trả về đường dẫn CSV trên máy đang chạy backend."""
    return {
        "file": str(CSV_FILE),
        "exists": CSV_FILE.exists(),
    }


@app.post("/api/command", tags=["Control"])
def send_command(command: CommandRequest) -> dict:
    """Publish lệnh bật/tắt bơm hoặc đổi chế độ lên topic cmd.

    Lưu ý: phản hồi published chỉ cho biết thư viện MQTT đã nhận yêu cầu gửi;
    không đồng nghĩa ESP32 đã thực thi. Trạng thái thực tế cần được xác nhận
    bằng bản tin status/data từ thiết bị.
    """
    if command.pump is None and command.mode is None:
        raise HTTPException(
            status_code=422,
            detail="Cần cung cấp ít nhất một trường pump hoặc mode.",
        )

    if command.mode == "AUTO" and command.pump is not None:
        raise HTTPException(status_code=422, detail="AUTO không được kèm pump.")
    if command.mode == "MANUAL" and command.pump is None:
        raise HTTPException(status_code=422, detail="MANUAL cần pump=0 hoặc 1.")
    with state_lock:
        if not mqtt_client.is_connected:
            raise HTTPException(status_code=503, detail="Backend chưa kết nối MQTT.")
        if latest_status is None or latest_status.get("state") != "online":
            raise HTTPException(status_code=503, detail="ESP32 chưa online; hãy thử lại khi thiết bị thức.")

    try:
        result = mqtt_client.publish_command(pump=command.pump, mode=command.mode)
    except (ConnectionError, RuntimeError, OSError) as error:
        logger.warning("Không gửi được lệnh MQTT: %s", error)
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        **result,
        "note": "Cần kiểm tra status/data để xác nhận ESP32 đã thực thi lệnh.",
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=False)
