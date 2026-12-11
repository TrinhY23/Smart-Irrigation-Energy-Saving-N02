/* Smart Irrigation - CE339 N02 | Dashboard */
"use strict";
const POLL_MS = 2000;
const $ = id => document.getElementById(id);
const buttons = ["pump-on", "pump-off", "auto-mode"].map($);
let connected = false;
let sending = false;
const stateClasses = ["status-online", "status-offline", "status-on", "status-off", "status-success", "status-error"];
function show(id, value, cls = "") {
  const el = $(id);
  el.textContent = value;
  el.classList.remove(...stateClasses);
  if (cls) el.classList.add(cls);
}
function updateButtons() {
  buttons.forEach(button => { button.disabled = !connected || sending; });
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
function render(result) {
  connected = result.mqtt_connected === true;
  show("mqtt-status", connected ? "Đã kết nối" : "Mất kết nối", connected ? "status-online" : "status-offline");
  const data = result.data || {};
  const status = result.device_status || {};
  const labels = { online: "Online", offline: "Offline", ack: "ACK (đã phản hồi)" };
  show("device-status", connected ? (labels[status.state] || "Chưa xác định") : "Chưa xác định", connected && status.state === "online" ? "status-online" : connected && status.state === "offline" ? "status-offline" : "");
  for (const key of ["soil", "temp", "hum"]) show(key, number(data[key]));
  show("count", number(data.count, 0));
  // ACK mới hơn dữ liệu cảm biến có thể xác nhận trạng thái bơm/chế độ.
  const newerAck = status.state === "ack" && Date.parse(status.received_at_utc) >= (Date.parse(data.received_at_utc) || 0);
  const pump = newerAck ? (status.pump ?? data.pump) : data.pump;
  const mode = newerAck ? (status.mode ?? data.mode) : data.mode;
  show("pump-state", pump === 1 ? "ON" : pump === 0 ? "OFF" : "Chưa xác định", pump === 1 ? "status-on" : pump === 0 ? "status-off" : "");
  show("mode", mode === "AUTO" || mode === "MANUAL" ? mode : "Chưa xác định");
  const time = new Date(data.received_at_utc);
  show("last-updated", Number.isNaN(time.getTime()) ? "Chưa có dữ liệu" : time.toLocaleString("vi-VN"));
  if (!Number.isNaN(time.getTime())) $("last-updated").dateTime = time.toISOString();
  else $("last-updated").removeAttribute("datetime");
  updateButtons();
}
let firstPoll = true;
async function poll() {
  try {
    render(await request("/api/latest"));
    if (firstPoll && !sending) show("command-message", connected ? "Sẵn sàng gửi lệnh điều khiển." : "Backend chưa kết nối MQTT.");
    firstPoll = false;
  } catch (error) {
    connected = false;
    show("mqtt-status", "Không truy cập được Backend", "status-offline");
    show("device-status", "Chưa xác định");
    show("command-message", "Lỗi cập nhật: " + error.message, "status-error");
    updateButtons();
  } finally {
    setTimeout(poll, POLL_MS);
  }
}
async function sendCommand(payload) {
  if (!connected || sending) return;
  sending = true;
  updateButtons();
  show("command-message", "Đang gửi lệnh...");
  try {
    const result = await request("/api/command", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload)
    });
    if (result.result !== "published") throw new Error("Backend chưa xác nhận yêu cầu gửi.");
    show("command-message", "Backend đã tiếp nhận yêu cầu gửi MQTT. Đang chờ dữ liệu hoặc ACK từ thiết bị để xác nhận trạng thái.", "status-success");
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
