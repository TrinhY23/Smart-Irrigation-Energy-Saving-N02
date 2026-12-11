"""CSV data logger cho he thong Smart Irrigation - CE339 nhom N02.

Module nay tach rieng chuc nang luu telemetry MQTT ra CSV. Cac truong du lieu
khop voi CONTRACT.md va schema dang dung trong app.py.

Mac dinh tao file:
    backend/data/irrigation.csv

Vi du su dung:
    from data_logger import DataLogger

    data_logger = DataLogger()
    data_logger.append({
        "received_at_utc": "2026-12-11T02:00:00.000+00:00",
        "ts_device_ms": 1765169270000,
        "soil": 25.4,
        "temp": 31.2,
        "hum": 64.5,
        "pump": 1,
        "count": 1,
        "mode": "AUTO",
        "seq": 1,
    })

Luu y:
- Module nay chi ghi CSV, khong ket noi MQTT va khong chay FastAPI.
- Timestamp received_at_utc la thoi diem backend nhan ban tin.
- ts_device_ms la timestamp do ESP32 gui trong truong JSON "ts".
"""

from __future__ import annotations

import csv
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional


DEFAULT_COLUMNS = (
    "received_at_utc",
    "ts_device_ms",
    "soil",
    "temp",
    "hum",
    "pump",
    "count",
    "mode",
    "seq",
)


class DataLogger:
    """Ghi moi ban tin telemetry thanh mot dong trong file CSV.

    Args:
        csv_path: Duong dan file CSV. Neu bo trong, file duoc tao tai
            thu muc data/ cung cap voi module nay.
        columns: Danh sach cot CSV. Mac dinh theo hop dong N02.

    Phuong thuc append() duoc bao ve bang lock de co the goi an toan tu
    MQTT callback thread va cac thread khac trong backend.
    """

    def __init__(
        self,
        csv_path: Optional[str | Path] = None,
        columns: Iterable[str] = DEFAULT_COLUMNS,
    ) -> None:
        self.csv_path = (
            Path(csv_path).expanduser().resolve()
            if csv_path is not None
            else Path(__file__).resolve().parent / "data" / "irrigation.csv"
        )
        self.columns = tuple(columns)

        if not self.columns:
            raise ValueError("Danh sach cot CSV khong duoc rong.")
        if len(set(self.columns)) != len(self.columns):
            raise ValueError("Danh sach cot CSV khong duoc co cot trung lap.")

        self._lock = threading.Lock()
        self.ensure_file()

    def ensure_file(self) -> None:
        """Tao thu muc va header CSV neu file chua ton tai hoac dang rong."""
        with self._lock:
            self.csv_path.parent.mkdir(parents=True, exist_ok=True)

            if not self.csv_path.exists() or self.csv_path.stat().st_size == 0:
                with self.csv_path.open(
                    "w", newline="", encoding="utf-8-sig"
                ) as csv_file:
                    writer = csv.DictWriter(
                        csv_file,
                        fieldnames=self.columns,
                        extrasaction="ignore",
                    )
                    writer.writeheader()
                    csv_file.flush()

    def append(self, record: Mapping[str, Any]) -> None:
        """Ghi mot record vao CSV, giu lai cac dong cu.

        Neu record chua co received_at_utc, module tu dong gan thoi diem hien
        tai theo UTC. Cac cot khong co trong record se de trong.
        """
        if not isinstance(record, Mapping):
            raise TypeError("record phai la mot mapping/dictionary.")

        row = {column: record.get(column) for column in self.columns}
        if "received_at_utc" in self.columns and not row.get("received_at_utc"):
            row["received_at_utc"] = datetime.now(timezone.utc).isoformat(
                timespec="milliseconds"
            )

        with self._lock:
            self.csv_path.parent.mkdir(parents=True, exist_ok=True)
            needs_header = (
                not self.csv_path.exists() or self.csv_path.stat().st_size == 0
            )

            with self.csv_path.open(
                "a", newline="", encoding="utf-8-sig"
            ) as csv_file:
                writer = csv.DictWriter(
                    csv_file,
                    fieldnames=self.columns,
                    extrasaction="ignore",
                )
                if needs_header:
                    writer.writeheader()
                writer.writerow(row)
                csv_file.flush()

    def read_recent(self, limit: int = 100) -> list[dict[str, str]]:
        """Doc toi da limit dong moi nhat tu CSV.

        Ham nay huu ich khi backend khoi dong lai va can nap lai lich su cho
        Dashboard. Cac gia tri doc tu CSV duoi dang chuoi.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit phai la so nguyen lon hon hoac bang 1.")

        with self._lock:
            if not self.csv_path.exists() or self.csv_path.stat().st_size == 0:
                return []

            with self.csv_path.open(
                "r", newline="", encoding="utf-8-sig"
            ) as csv_file:
                reader = csv.DictReader(csv_file)
                rows = list(reader)

        return rows[-limit:]

    def get_file_info(self) -> dict[str, Any]:
        """Tra ve duong dan, trang thai ton tai va so dong du lieu cua CSV."""
        with self._lock:
            exists = self.csv_path.exists()
            size_bytes = self.csv_path.stat().st_size if exists else 0

            row_count = 0
            if exists and size_bytes > 0:
                with self.csv_path.open(
                    "r", newline="", encoding="utf-8-sig"
                ) as csv_file:
                    row_count = max(sum(1 for _ in csv.reader(csv_file)) - 1, 0)

        return {
            "file": str(self.csv_path),
            "exists": exists,
            "size_bytes": size_bytes,
            "rows": row_count,
            "columns": list(self.columns),
        }


if __name__ == "__main__":
    # Kiem tra nhanh khi chay: python data_logger.py
    logger = DataLogger()
    print("CSV logger san sang:")
    for key, value in logger.get_file_info().items():
        print(f"{key}: {value}")
