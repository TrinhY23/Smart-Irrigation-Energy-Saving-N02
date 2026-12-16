"""MQTT client cho he thong Smart Irrigation - nhom CE339 N02.

Module nay phu trach rieng viec giao tiep MQTT:
- Ket noi toi broker cong cong.
- Subscribe topic data va status.
- Chuyen payload nhan duoc cho cac callback cua app.py.
- Publish lenh dieu khien len topic cmd.

Cai dat:
    pip install "paho-mqtt>=2.0"

Vi du su dung trong app.py:
    from mqtt_client import MQTTClient

    mqtt_service = MQTTClient(
        on_data_message=handle_data_message,
        on_status_message=handle_status_message,
    )
    mqtt_service.start()

Luu y: Module nay khong tu ghi CSV va khong chay API. app.py tiep tuc dam
nhiem xu ly du lieu, luu CSV va cung cap REST API.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Callable, Optional, Union

import paho.mqtt.client as mqtt


logger = logging.getLogger("smart-irrigation.mqtt")

Payload = Union[bytes, bytearray]
MessageCallback = Callable[[bytes], None]
ConnectionCallback = Callable[[bool, Optional[str]], None]


class MQTTClient:
    """Quan ly ket noi MQTT cua he thong N02.

    Args:
        on_data_message: Ham duoc goi khi nhan JSON tren topic data.
        on_status_message: Ham duoc goi khi nhan JSON tren topic status.
        on_connection_change: Ham tuy chon, duoc goi khi trang thai ket noi thay doi.
        host: MQTT broker. Mac dinh doc tu bien moi truong MQTT_HOST.
        port: Cong MQTT TCP. Mac dinh doc tu MQTT_PORT.
        client_id: ID client. Mac dinh doc tu MQTT_CLIENT_ID.

    Topic va broker mac dinh theo docs/CONTRACT.md cua nhom CE339 N02.
    """

    TOPIC_DATA = "ce339/N02/data"
    TOPIC_CMD = "ce339/N02/cmd"
    TOPIC_STATUS = "ce339/N02/status"

    def __init__(
        self,
        on_data_message: Optional[MessageCallback] = None,
        on_status_message: Optional[MessageCallback] = None,
        on_connection_change: Optional[ConnectionCallback] = None,
        host: Optional[str] = None,
        port: Optional[int] = None,
        client_id: Optional[str] = None,
        keepalive: int = 60,
    ) -> None:
        self.host = host or os.getenv("MQTT_HOST", "broker.hivemq.com")
        self.port = port or int(os.getenv("MQTT_PORT", "1883"))
        self.client_id = client_id or os.getenv(
            "MQTT_CLIENT_ID", "ce339_N02_dash"
        )
        self.keepalive = keepalive

        self.on_data_message = on_data_message
        self.on_status_message = on_status_message
        self.on_connection_change = on_connection_change

        self._client: Optional[mqtt.Client] = None
        self._connected = False
        self._last_error: Optional[str] = None
        self._lock = threading.RLock()

    @property
    def is_connected(self) -> bool:
        """Tra ve True neu MQTT client dang ket noi voi broker."""
        with self._lock:
            client = self._client
            connected = self._connected

        return bool(client is not None and connected and client.is_connected())

    @property
    def last_error(self) -> Optional[str]:
        """Loi ket noi gan nhat (neu co)."""
        with self._lock:
            return self._last_error

    def connection_info(self) -> dict:
        """Thong tin ket noi de app.py dua vao API health."""
        return {
            "connected": self.is_connected,
            "host": self.host,
            "port": self.port,
            "client_id": self.client_id,
            "last_error": self.last_error,
        }

    def start(self) -> None:
        """Khoi dong MQTT loop va ket noi khong dong bo toi broker."""
        with self._lock:
            if self._client is not None:
                logger.info("MQTT client da duoc khoi dong.")
                return

            try:
                client = mqtt.Client(
                    callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                    client_id=self.client_id,
                    protocol=mqtt.MQTTv311,
                )
                client.on_connect = self._on_connect
                client.on_disconnect = self._on_disconnect
                client.on_message = self._on_message
                client.reconnect_delay_set(min_delay=1, max_delay=30)

                self._client = client
                self._connected = False
                self._last_error = None

                # connect_async khong lam tre qua trinh khoi dong FastAPI.
                client.connect_async(self.host, self.port, keepalive=self.keepalive)
                client.loop_start()

                logger.info(
                    "Dang ket noi MQTT toi %s:%s voi client ID %s ...",
                    self.host,
                    self.port,
                    self.client_id,
                )
            except Exception as exc:
                self._client = None
                self._connected = False
                self._last_error = str(exc)
                logger.exception("Khong the khoi dong MQTT client.")
                self._notify_connection_change(False, self._last_error)

    def stop(self) -> None:
        """Ngat ket noi va dung vong lap MQTT."""
        with self._lock:
            client = self._client
            self._client = None
            self._connected = False

        if client is not None:
            try:
                if client.is_connected():
                    client.disconnect()
                client.loop_stop()
            except Exception:
                logger.exception("Loi khi dung MQTT client.")

        self._notify_connection_change(False, None)
        logger.info("Da dung MQTT client.")

    def publish_json(
        self,
        topic: str,
        payload: dict,
        qos: int = 0,
        retain: bool = False,
    ) -> dict:
        """Publish mot Python dict duoi dang JSON len topic MQTT.

        Ham chi xac nhan thu vien MQTT chap nhan yeu cau publish; no khong
        khang dinh ESP32 da nhan hoac thuc thi lenh.
        """
        if not isinstance(payload, dict):
            raise TypeError("payload phai la mot dict.")
        if qos not in (0, 1, 2):
            raise ValueError("QoS chi duoc la 0, 1 hoac 2.")

        client = self._get_connected_client()
        message_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        result = client.publish(topic, message_json, qos=qos, retain=retain)

        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"Publish MQTT that bai, rc={result.rc}.")

        logger.info("Da publish len %s: %s", topic, message_json)
        return {
            "topic": topic,
            "payload": payload,
            "qos": qos,
            "retain": retain,
            "mid": result.mid,
            "result": "published",
        }

    def publish_command(
        self,
        pump: Optional[int] = None,
        mode: Optional[str] = None,
        ts: Optional[int] = None,
    ) -> dict:
        """Gui lenh dieu khien theo muc 3.2 cua CONTRACT.md.

        pump: 1 = bat bom, 0 = tat bom. Co the bo trong neu chi doi mode.
        mode: AUTO hoac MANUAL. Co the bo trong neu chi dieu khien pump.
        AUTO khong kem pump; MANUAL phai co pump.
        ts: Unix timestamp tinh bang mili giay; tu tao neu khong truyen vao.
        Firmware M8 yeu cau ts tu 2024-01-01 UTC va nam trong uint64.
        """
        if pump is None and mode is None:
            raise ValueError("Can cung cap it nhat mot truong pump hoac mode.")

        if pump is not None:
            if isinstance(pump, bool) or not isinstance(pump, int) or pump not in (0, 1):
                raise ValueError("pump chi nhan so nguyen 0 hoac 1.")

        if mode is not None and mode not in ("AUTO", "MANUAL"):
            raise ValueError("mode chi nhan AUTO hoac MANUAL.")

        # Firmware M8: AUTO chi doi mode; MANUAL phai chi dinh pump.
        if mode == "AUTO" and pump is not None:
            raise ValueError("AUTO khong duoc kem pump.")
        if mode == "MANUAL" and pump is None:
            raise ValueError("MANUAL can pump=0 hoac 1.")

        if ts is None:
            ts = int(time.time() * 1000)
        if (isinstance(ts, bool) or not isinstance(ts, int)
                or not 1704067200000 <= ts <= 2**64 - 1):
            raise ValueError("ts phai la Unix epoch ms tu 2024-01-01 UTC va nam trong uint64.")

        payload = {"ts": ts}
        if pump is not None:
            payload["pump"] = pump
        if mode is not None:
            payload["mode"] = mode

        # CONTRACT.md quy dinh cmd dung QoS 1 va khong retain.
        return self.publish_json(
            topic=self.TOPIC_CMD,
            payload=payload,
            qos=1,
            retain=False,
        )

    def _get_connected_client(self) -> mqtt.Client:
        with self._lock:
            client = self._client

        if client is None or not self.is_connected:
            raise ConnectionError("MQTT client chua ket noi broker.")
        return client

    def _notify_connection_change(
        self, connected: bool, error: Optional[str]
    ) -> None:
        if self.on_connection_change is None:
            return
        try:
            self.on_connection_change(connected, error)
        except Exception:
            logger.exception("Loi trong callback on_connection_change.")

    # ------------------------------------------------------------------
    # Paho MQTT callbacks (Callback API v2, paho-mqtt >= 2.0)
    # ------------------------------------------------------------------
    def _on_connect(
        self,
        client: mqtt.Client,
        userdata,
        connect_flags,
        reason_code,
        properties,
    ) -> None:
        code = getattr(reason_code, "value", reason_code)

        if code == 0:
            with self._lock:
                self._connected = True
                self._last_error = None

            logger.info("Da ket noi MQTT broker %s:%s.", self.host, self.port)

            subscribe_result, message_id = client.subscribe(
                [(self.TOPIC_DATA, 0), (self.TOPIC_STATUS, 0)]
            )
            if subscribe_result != mqtt.MQTT_ERR_SUCCESS:
                logger.error("Subscribe that bai, rc=%s.", subscribe_result)
            else:
                logger.info(
                    "Da subscribe %s va %s (mid=%s).",
                    self.TOPIC_DATA,
                    self.TOPIC_STATUS,
                    message_id,
                )

            self._notify_connection_change(True, None)
        else:
            error = f"Broker tu choi ket noi: {reason_code}"
            with self._lock:
                self._connected = False
                self._last_error = error
            logger.error(error)
            self._notify_connection_change(False, error)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata,
        disconnect_flags,
        reason_code,
        properties,
    ) -> None:
        code = getattr(reason_code, "value", reason_code)
        error = None if code == 0 else f"MQTT bi ngat ket noi: {reason_code}"

        with self._lock:
            self._connected = False
            if error is not None:
                self._last_error = error

        if error:
            logger.warning(error)
        else:
            logger.info("Da ngat ket noi MQTT theo yeu cau.")

        self._notify_connection_change(False, error)

    def _on_message(
        self,
        client: mqtt.Client,
        userdata,
        message: mqtt.MQTTMessage,
    ) -> None:
        """Chuyen payload den callback tu app.py; loi xu ly khong lam chet MQTT."""
        try:
            if message.topic == self.TOPIC_DATA:
                if self.on_data_message is not None:
                    self.on_data_message(bytes(message.payload))
            elif message.topic == self.TOPIC_STATUS:
                if self.on_status_message is not None:
                    self.on_status_message(bytes(message.payload))
            else:
                logger.debug("Bo qua topic khong duoc dang ky: %s", message.topic)
        except Exception:
            logger.exception("Loi khi xu ly MQTT message tren topic %s.", message.topic)
