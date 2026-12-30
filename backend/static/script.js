/* Smart Irrigation - CE339 N02 | Dashboard 2.1 */
"use strict";
const POLL_MS = 2000;
const ACK_TIMEOUT_MS = 15000;
const $ = id => document.getElementById(id);
const buttons = ["pump-on", "pump-off", "auto-mode"].map($);
const stateClasses = ["status-online", "status-offline", "status-on", "status-off", "status-success", "status-error"];
let connected = false, deviceOnline = false, sending = false;
let pending = null, lastAck = null, initialized = false;
function show(id, value, cls = "") {
  const el = $(id);
  el.textContent = value;
  el.classList.remove(...stateClasses);
  if (cls) el.classList.add(cls);
}
function updateButtons() {
  buttons.forEach(button => { button.disabled = !connected || !deviceOnline || sending || pending !== null; });
}
async function request(url, options = {}) {
  const response = await fetch(url, { cache: "no-store", ...options, signal: AbortSignal.timeout(8000) });
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : `HTTP ${response.status}`);
  return body;
}
function number(value, decimals = 1) {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(decimals) : "--";
}
function readyMessage() {
  return !connected ? "Backend chưa kết nối MQTT." : !deviceOnline ? "ESP32 chưa online. Điều khiển đang bị khóa." : "Sẵn sàng gửi lệnh điều khiển.";
}
function checkAck() {
  if (!pending) return;
  const ack = lastAck;
  const stamp = Date.parse(ack?.received_at_utc);
  const fresh = ack?.state === "ack" && Number.isFinite(stamp) && stamp >= pending.sentAt && ack.received_at_utc !== pending.previousAck;
  const matches = fresh && ack.mode === pending.payload.mode && (pending.payload.pump === undefined || ack.pump === pending.payload.pump);
  if (matches) {
    pending = null;
    show("command-message", "Đã nhận ACK phù hợp từ ESP32.", "status-success");
  } else if (!connected || !deviceOnline || Date.now() >= pending.deadline) {
    pending = null;
    show("command-message", "Chưa xác nhận được lệnh từ ESP32. Kiểm tra trạng thái thiết bị trước khi thử lại.", "status-error");
  }
  updateButtons();
}
function render(result) {
  const wasReady = connected && deviceOnline;
  connected = result.mqtt_connected === true;
  deviceOnline = connected && result.device_online === true;
  const data = result.data || {};
  const status = result.device_status || {};
  lastAck = result.last_ack || null;
  show("mqtt-status", connected ? "Đã kết nối" : "Mất kết nối", connected ? "status-online" : "status-offline");
  show("device-status", deviceOnline ? "Online" : connected && status.state === "offline" ? "Offline" : "Chưa xác định", deviceOnline ? "status-online" : connected && status.state === "offline" ? "status-offline" : "");
  for (const key of ["soil", "temp", "hum"]) show(key, number(data[key]));
  show("count", number(data.count, 0));
  // Backend 2.1 đã chọn telemetry mới nhất và hợp nhất ACK nếu phù hợp.
  // Không tự ghi đè pump/mode bằng ACK cũ tại trình duyệt.
  const pump = data.pump, mode = data.mode;
  show("pump-state", pump === 1 ? "ON" : pump === 0 ? "OFF" : "Chưa xác định", pump === 1 ? "status-on" : pump === 0 ? "status-off" : "");
  show("mode", mode === "AUTO" || mode === "MANUAL" ? mode : "Chưa xác định");
  const time = new Date(data.received_at_utc);
  show("last-updated", Number.isNaN(time.getTime()) ? "Chưa có dữ liệu" : time.toLocaleString("vi-VN"));
  if (!Number.isNaN(time.getTime())) $("last-updated").dateTime = time.toISOString();
  else $("last-updated").removeAttribute("datetime");
  if (!sending && !pending && (!initialized || wasReady !== (connected && deviceOnline))) show("command-message", readyMessage());
  initialized = true;
  checkAck();
  updateButtons();
}
async function poll() {
  try {
    render(await request("/api/latest"));
  } catch (error) {
    connected = false;
    deviceOnline = false;
    initialized = false;
    show("mqtt-status", "Không truy cập được Backend", "status-offline");
    show("device-status", "Chưa xác định");
    checkAck();
    show("command-message", "Lỗi cập nhật: " + error.message, "status-error");
    updateButtons();
  } finally {
    setTimeout(poll, POLL_MS);
  }
}
async function sendCommand(payload) {
  if (!connected || !deviceOnline || sending || pending) return;
  sending = true;
  const previousAck = lastAck?.received_at_utc;
  updateButtons();
  show("command-message", "Đang gửi lệnh...");
  try {
    const result = await request("/api/command", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload)
    });
    if (result.result !== "published") throw new Error("Backend chưa xác nhận yêu cầu gửi.");
    const sentAt = result.payload?.ts;
    if (!Number.isFinite(sentAt)) throw new Error("Thiếu timestamp lệnh từ Backend.");
    pending = { payload, sentAt, previousAck, deadline: Date.now() + ACK_TIMEOUT_MS };
    show("command-message", "Đã gửi yêu cầu MQTT. Đang chờ ACK từ ESP32...");
    checkAck();
  } catch (error) {
    show("command-message", "Không xác nhận được việc gửi lệnh: " + error.message, "status-error");
  } finally {
    sending = false;
    updateButtons();
  }
}
$("pump-on").addEventListener("click", () => sendCommand({ pump: 1, mode: "MANUAL" }));
$("pump-off").addEventListener("click", () => sendCommand({ pump: 0, mode: "MANUAL" }));
$("auto-mode").addEventListener("click", () => sendCommand({ mode: "AUTO" }));
updateButtons();
poll();
