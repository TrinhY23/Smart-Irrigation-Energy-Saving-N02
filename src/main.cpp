#include <Arduino.h>
#include <DHT.h>
#include <math.h>
#include <string.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <time.h>
#include <sys/time.h>
#include <esp_sleep.h>
#include <esp_idf_version.h>
#include <esp_system.h>
#include <driver/gpio.h>

// GPIO theo CONTRACT.md - N02
constexpr uint8_t PIN_SOIL_POT = 34;
constexpr uint8_t PIN_DHT = 4;
constexpr uint8_t PIN_RELAY = 26;
constexpr uint8_t PIN_LED = 27;
constexpr uint8_t PIN_BTN = 18;
constexpr float SOIL_LOW = 30.0f;
constexpr float SOIL_HIGH = 60.0f;
constexpr unsigned long DEBOUNCE_MS = 50;
constexpr unsigned long SENSOR_MS = 2000;
DHT dht(PIN_DHT, DHT22);

enum class Mode { AUTO, MANUAL };
// M6: 0 = real deep sleep; 1 = simulated sleep; 2 = continuous integration demo.
constexpr int SLEEP_MODE = 2; // Wokwi fallback: simulated sleep, not hardware deep sleep.
// Wokwi diagnostic only. Enable on physical hardware with verified safe outputs.
constexpr bool USE_GPIO_HOLD = false;
constexpr uint32_t SLEEP_SEC = 10;
constexpr unsigned long ACTIVE_MIN_MS = 30000, ACTIVE_MAX_MS = 60000;
constexpr unsigned long CMD_WINDOW_MS = 5000;
constexpr unsigned long MAX_PUMP_MS = 60000;
RTC_DATA_ATTR uint32_t rtcMagic = 0, rtcBoot = 0, rtcCount = 0, rtcSeq = 0;
RTC_DATA_ATTR bool rtcManual = false, rtcInhibit = false;
constexpr uint32_t RTC_MAGIC = 0x4E303238;
unsigned long awakeSince = 0, onlineSince = 0, pumpSince = 0;
bool sentThisCycle = false, autoInhibit = false;
Mode mode = Mode::AUTO;
bool pumpState = false;
uint32_t wateringCount = 0;
int lastBtnReading = HIGH;
int stableBtn = HIGH;
unsigned long lastDebounceMs = 0;
unsigned long lastSensorMs = 0;

// M3: Non-blocking Wi-Fi retry and asynchronous SNTP.
constexpr unsigned long WIFI_TIMEOUT_MS = 15000;
constexpr unsigned long WIFI_RETRY_MS = 10000;
constexpr unsigned long NTP_TIMEOUT_MS = 20000;
constexpr unsigned long NTP_RETRY_MS = 30000;
constexpr int64_t MIN_VALID_EPOCH = 1704067200LL; // 2024-01-01 UTC
bool wifiConnecting = false, wifiWasOnline = false;
bool testOffline = false; // Serial X/N: deterministic Wi-Fi outage test
bool ntpWaiting = false, ntpReported = false;
unsigned long wifiAttemptMs = 0, wifiRetryMs = 0, ntpAttemptMs = 0;

bool epochMillis(uint64_t &out) {
  struct timeval tv;
  if (gettimeofday(&tv, nullptr) != 0 || tv.tv_sec < MIN_VALID_EPOCH) return false;
  out = (uint64_t)tv.tv_sec * 1000ULL + (uint64_t)tv.tv_usec / 1000ULL;
  return true;
}
void startWifi(unsigned long now) {
  if (testOffline) return;
  Serial.println("[WIFI] Connecting Wokwi-GUEST...");
  WiFi.begin("Wokwi-GUEST", "", 6);
  wifiConnecting = true;
  wifiAttemptMs = now;
}
void startNtp(unsigned long now) {
  Serial.println("[NTP] Requesting UTC time...");
  configTime(0, 0, "pool.ntp.org", "time.google.com");
  ntpAttemptMs = now;
  ntpWaiting = true;
}
void serviceNetwork() {
  if (testOffline) return;
  unsigned long now = millis();
  if (WiFi.status() == WL_CONNECTED) {
    if (!wifiWasOnline) {
      wifiWasOnline = true;
      wifiConnecting = false;
      Serial.print("[WIFI] Connected | IP: ");
      Serial.println(WiFi.localIP());
      startNtp(now);
    }
    uint64_t ts;
    if (epochMillis(ts)) {
      if (!ntpReported) {
        Serial.printf("[NTP] Time valid | ts=%llu\r\n", (unsigned long long)ts);
        ntpReported = true;
      }
      ntpWaiting = false;
    } else if (ntpWaiting && now - ntpAttemptMs >= NTP_TIMEOUT_MS) {
      Serial.println("[NTP] Timeout; local control continues.");
      ntpWaiting = false;
    } else if (!ntpWaiting && now - ntpAttemptMs >= NTP_RETRY_MS) {
      startNtp(now);
    }
    return;
  }
  if (wifiWasOnline) {
    wifiWasOnline = false;
    wifiConnecting = false;
    ntpWaiting = false;
    wifiRetryMs = now;
    Serial.println("[WIFI] Disconnected; local control continues.");
  }
  if (wifiConnecting && now - wifiAttemptMs >= WIFI_TIMEOUT_MS) {
    WiFi.disconnect();
    wifiConnecting = false;
    wifiRetryMs = now;
    Serial.println("[WIFI] Timeout; retry scheduled.");
  } else if (!wifiConnecting && now - wifiRetryMs >= WIFI_RETRY_MS) {
    startWifi(now);
  }
}
// M5: MQTT telemetry and remote control.
constexpr char MQTT_HOST[] = "broker.hivemq.com";
constexpr uint16_t MQTT_PORT = 1883;
constexpr char MQTT_ID[] = "ce339_N02_esp32";
constexpr char TOPIC_DATA[] = "ce339/N02/data";
constexpr char TOPIC_CMD[] = "ce339/N02/cmd";
constexpr char TOPIC_STATUS[] = "ce339/N02/status";
void onMqttCommand(char* topic, byte* payload, unsigned int length);
constexpr unsigned long MQTT_RETRY_MS = 10000;
constexpr unsigned long PUBLISH_MS = 10000;
WiFiClient mqttTransport;
PubSubClient mqtt(mqttTransport);
unsigned long lastMqttAttempt = 0, lastPublishMs = 0;
bool mqttAttempted = false, publishedOnce = false;
uint32_t telemetrySeq = 0;
// M8: bounded FIFO; records are snapshots, never regenerated on replay.
constexpr uint16_t BUFFER_CAPACITY = 32;
constexpr unsigned long REPLAY_MS = 150;
struct TelemetryRecord {
  uint64_t ts;
  uint32_t seq, count, capturedMs, boot;
  float soil, temp, hum;
  uint8_t pump, manual;
};
RTC_DATA_ATTR TelemetryRecord offlineQueue[BUFFER_CAPACITY] = {};
RTC_DATA_ATTR uint16_t queueHead = 0, queueSize = 0;
RTC_DATA_ATTR uint32_t droppedRecords = 0;
unsigned long lastReplayMs = 0;
// Actual hardware retention is not verified in Wokwi.
void popRecord() {
  queueHead = (queueHead + 1) % BUFFER_CAPACITY;
  --queueSize;
}
void flushTelemetry(bool immediate = false) {
  if (!queueSize || !mqtt.connected()) return;
  unsigned long now = millis();
  if (!immediate && now - lastReplayMs < REPLAY_MS) return;
  lastReplayMs = now;
  TelemetryRecord &r = offlineQueue[queueHead];
  if (!r.ts) {
    uint64_t anchor;
    if (!epochMillis(anchor)) return;
    // In simulated sleep millis remains continuous, but rtcBoot increments.
    // A real deep-sleep reset invalidates the old monotonic time base.
    if (SLEEP_MODE == 0 && r.boot != rtcBoot) {
      Serial.printf("[BUFFER] DROP no clock across hardware reset | seq=%lu\r\n", (unsigned long)r.seq);
      ++droppedRecords; popRecord(); return;
    }
    uint32_t age = (uint32_t)(now - r.capturedMs);
    if (anchor < age + (uint64_t)MIN_VALID_EPOCH * 1000ULL) return;
    r.ts = anchor - age;
    Serial.printf("[BUFFER] Estimated capture ts | seq=%lu ts=%llu\r\n", (unsigned long)r.seq, (unsigned long long)r.ts);
  }
  JsonDocument doc;
  doc["soil"] = roundf(r.soil * 10.0f) / 10.0f;
  doc["temp"] = roundf(r.temp * 10.0f) / 10.0f;
  doc["hum"] = roundf(r.hum * 10.0f) / 10.0f;
  doc["pump"] = r.pump;
  doc["count"] = r.count;
  doc["mode"] = r.manual ? "MANUAL" : "AUTO";
  doc["seq"] = r.seq;
  doc["ts"] = r.ts;
  char payload[256];
  if (measureJson(doc) >= sizeof(payload)) return;
  size_t len = serializeJson(doc, payload, sizeof(payload));
  bool ok = mqtt.publish(TOPIC_DATA, reinterpret_cast<const uint8_t*>(payload), len, false);
  Serial.printf("[MQTT] %s | %s | %s\r\n", ok ? "TX" : "TX FAILED", TOPIC_DATA, payload);
  if (ok) {
    sentThisCycle = true;
    unsigned long seq = r.seq;
    popRecord();
    Serial.printf("[BUFFER] SENT | seq=%lu pending=%u dropped=%lu\r\n", seq, (unsigned)queueSize, (unsigned long)droppedRecords);
  }
}

void serviceMqtt() {
  if (WiFi.status() != WL_CONNECTED) {
    if (mqttTransport.connected()) mqttTransport.stop();
    mqttAttempted = false;
    return;
  }
  if (mqtt.connected()) {
    mqtt.loop();
    return;
  }
  unsigned long now = millis();
  if (mqttAttempted && now - lastMqttAttempt < MQTT_RETRY_MS) return;
  mqttAttempted = true;
  lastMqttAttempt = now;
  Serial.println("[MQTT] Connecting...");
  if (mqtt.connect(MQTT_ID, TOPIC_STATUS, 0, true, "{\"state\":\"offline\"}")) {
    Serial.println("[MQTT] Connected");
    if (!mqtt.subscribe(TOPIC_CMD, 1) ||
        !mqtt.publish(TOPIC_STATUS, "{\"state\":\"online\"}", true)) {
      Serial.println("[MQTT] Subscribe/status failed; retry scheduled.");
      mqttTransport.stop();
      return;
    }
    Serial.println("[MQTT] SUB | ce339/N02/cmd");
    Serial.println("[MQTT] STATUS | online (retained)");
    onlineSince = millis();
  } else {
    Serial.printf("[MQTT] Failed | rc=%d; retry scheduled.\r\n", mqtt.state());
  }
}
const char* modeName() { return mode == Mode::AUTO ? "AUTO" : "MANUAL"; }
void applyOutputs(bool on) {
  digitalWrite(PIN_RELAY, on ? HIGH : LOW);
  digitalWrite(PIN_LED, on ? HIGH : LOW);
}
void setPump(bool on, const char* source) {
  if (on == pumpState) return;
  pumpState = on;
  applyOutputs(on);
  if (on) { ++wateringCount; pumpSince = millis(); }
  Serial.printf("[PUMP] %s -> %s | count=%lu\r\n", source,
                on ? "ON" : "OFF", (unsigned long)wateringCount);
}
float soilPercent(int raw) {
  return constrain(raw / 4095.0f * 100.0f, 0.0f, 100.0f);
}
void updateAutoPump(float soil) {
  if (mode != Mode::AUTO) return;
  if (soil > SOIL_HIGH) { autoInhibit = false; setPump(false, "AUTO"); }
  else if (soil < SOIL_LOW && !autoInhibit) setPump(true, "AUTO");
}
void handleButton() {
  int reading = digitalRead(PIN_BTN);
  unsigned long now = millis();
  if (reading != lastBtnReading) {
    lastBtnReading = reading;
    lastDebounceMs = now;
  }
  if (now - lastDebounceMs >= DEBOUNCE_MS && reading != stableBtn) {
    stableBtn = reading;
    if (stableBtn == LOW) {
      mode = Mode::MANUAL;
      Serial.println("[MODE] MANUAL (button)");
      setPump(!pumpState, "BTN");
    }
  }
}
// Lenh Serial tam thoi de test AUTO truoc khi co MQTT.
void handleSerial() {
  while (Serial.available()) {
    int c = Serial.read();
    if (c == 'x' || c == 'X') {
      testOffline = true;
      if (mqtt.connected()) {
        if (mqtt.publish(TOPIC_STATUS, "{\"state\":\"offline\"}", true)) mqtt.disconnect();
      }
      mqttTransport.stop(); WiFi.disconnect(); WiFi.mode(WIFI_OFF);
      wifiConnecting = wifiWasOnline = ntpWaiting = ntpReported = false;
      mqttAttempted = false;
      Serial.println("[TEST] WIFI FORCED OFF");
    } else if (c == 'n' || c == 'N') {
      if (testOffline) {
        testOffline = false;
        WiFi.mode(WIFI_STA); WiFi.setAutoReconnect(false);
        startWifi(millis());
        Serial.println("[TEST] WIFI RESTORE");
      }
    } else if (c == 'q' || c == 'Q') {
      Serial.printf("[BUFFER] STATUS | pending=%u capacity=%u dropped=%lu\r\n", (unsigned)queueSize, (unsigned)BUFFER_CAPACITY, (unsigned long)droppedRecords);
    } else if (c == 'a' || c == 'A') {
      mode = Mode::AUTO;
      Serial.println("[MODE] AUTO (serial)");
      updateAutoPump(soilPercent(analogRead(PIN_SOIL_POT)));
    }
  }
}
// Accept only complete, valid commands; AUTO with pump is ambiguous.
// Timestamp is required by contract, but old example timestamps are accepted
// for functional demo. Latency is meaningful only for fresh commands.
void onMqttCommand(char* topic, byte* payload, unsigned int length) {
  if (strcmp(topic, TOPIC_CMD) != 0) return;
  const unsigned long rxMs = millis();
  JsonDocument cmd;
  if (length > 256 || deserializeJson(cmd, payload, length) || !cmd.is<JsonObject>()) {
    Serial.println("[CMD] Rejected: invalid JSON.");
    return;
  }
  // Iterate keys to distinguish missing fields from explicit null, without deprecated API.
  bool hasPump = false, hasMode = false;
  for (JsonPair kv : cmd.as<JsonObject>()) {
    if (strcmp(kv.key().c_str(), "pump") == 0) hasPump = true;
    if (strcmp(kv.key().c_str(), "mode") == 0) hasMode = true;
  }
  if (!cmd["ts"].is<uint64_t>() || cmd["ts"].as<uint64_t>() < 1704067200000ULL ||
      (hasPump && (!cmd["pump"].is<int>() || (cmd["pump"].as<int>() != 0 && cmd["pump"].as<int>() != 1))) ||
      (hasMode && !cmd["mode"].is<const char*>()) || (!hasMode && !hasPump)) {
    Serial.println("[CMD] Rejected: invalid fields.");
    return;
  }
  const char* requested = hasMode ? cmd["mode"].as<const char*>() : "MANUAL";
  if (strcmp(requested, "AUTO") == 0 && !hasPump) {
    mode = Mode::AUTO;
    Serial.println("[MODE] AUTO (MQTT)");
    updateAutoPump(soilPercent(analogRead(PIN_SOIL_POT)));
  } else if (strcmp(requested, "MANUAL") == 0 && hasPump) {
    mode = Mode::MANUAL;
    Serial.println("[MODE] MANUAL (MQTT)");
    setPump(cmd["pump"].as<int>() == 1, "MQTT");
  } else {
    Serial.println("[CMD] Rejected: unsupported mode/pump combination.");
    return;
  }
  const uint64_t sentTs = cmd["ts"].as<uint64_t>();
  uint64_t appliedTs = 0;
  bool clockValid = epochMillis(appliedTs);
  JsonDocument ack;
  ack["state"] = "ack";
  ack["pump"] = pumpState ? 1 : 0;
  ack["mode"] = modeName();
  ack["uptime_ms"] = millis();
  // Keep contract ACK schema; correlation and timing are logged locally.
  char response[160];
  serializeJson(ack, response, sizeof(response));
  bool ok = mqtt.publish(TOPIC_STATUS, response, false);
  Serial.printf("[MQTT] %s | %s | %s\r\n", ok ? "ACK" : "ACK FAILED", TOPIC_STATUS, response);
  Serial.printf("[LATENCY] local_rx_to_ack_ms=%lu | cmd_ts=%llu",
                millis() - rxMs, (unsigned long long)sentTs);
  if (clockValid && appliedTs >= sentTs && appliedTs - sentTs <= 60000ULL) {
    Serial.printf(" | cmd_to_apply_ms=%llu\r\n", (unsigned long long)(appliedTs - sentTs));
  } else {
    Serial.println(" | cmd_to_apply_ms=INVALID (clock or stale test timestamp)");
  }
}
void publishTelemetry(float soil, float temp, float hum) {
  unsigned long now = millis();
  if (publishedOnce && now - lastPublishMs < PUBLISH_MS) return;
  if (!isfinite(temp) || !isfinite(hum) || hum < 0.0f || hum > 100.0f) {
    Serial.println("[BUFFER] Skip invalid DHT22."); return;
  }
  lastPublishMs = now; publishedOnce = true;
  uint64_t ts = 0; epochMillis(ts);
  if (queueSize == BUFFER_CAPACITY) {
    Serial.printf("[BUFFER] FULL drop oldest | seq=%lu\r\n", (unsigned long)offlineQueue[queueHead].seq);
    popRecord(); ++droppedRecords;
  }
  uint16_t tail = (queueHead + queueSize) % BUFFER_CAPACITY;
  TelemetryRecord &r = offlineQueue[tail];
  r.ts = ts; r.seq = ++telemetrySeq; r.count = wateringCount;
  r.capturedMs = (uint32_t)now; r.boot = rtcBoot;
  r.soil = soil; r.temp = temp; r.hum = hum;
  r.pump = pumpState ? 1 : 0; r.manual = mode == Mode::MANUAL;
  ++queueSize;
  Serial.printf("[BUFFER] ENQUEUE | seq=%lu pending=%u ts=%llu\r\n", (unsigned long)r.seq, (unsigned)queueSize, (unsigned long long)r.ts);
}
void sampleSensors() {
  int raw = analogRead(PIN_SOIL_POT);
  float soil = soilPercent(raw);
  float temp = dht.readTemperature();
  float hum = dht.readHumidity();
  updateAutoPump(soil);
  Serial.printf("[SENSOR] Soil: %.1f%% (raw=%d) | ", soil, raw);
  if (isnan(temp) || isnan(hum)) Serial.print("DHT22: ERROR | ");
  else Serial.printf("Temp: %.1f C | Hum: %.1f%% | ", temp, hum);
  Serial.printf("Pump: %s | Mode: %s | Count: %lu",
                pumpState ? "ON" : "OFF", modeName(), (unsigned long)wateringCount);
  uint64_t ts;
  Serial.printf(" | WiFi: %s", WiFi.status() == WL_CONNECTED ? "ON" : "OFF");
  if (epochMillis(ts)) Serial.printf(" | ts=%llu\r\n", (unsigned long long)ts);
  else Serial.println(" | ts=INVALID");
  publishTelemetry(soil, temp, hum);
}
void setup() {
  Serial.begin(115200);
  pinMode(PIN_RELAY, OUTPUT);
  pinMode(PIN_LED, OUTPUT);
  applyOutputs(false);
  if (USE_GPIO_HOLD) {
    gpio_deep_sleep_hold_dis();
    gpio_hold_dis((gpio_num_t)PIN_RELAY);
    gpio_hold_dis((gpio_num_t)PIN_LED);
  }
  applyOutputs(false);
  pinMode(PIN_BTN, INPUT_PULLUP);
  analogReadResolution(12);
  dht.begin();
  Serial.println("\r\n=== CE339 N02 - M8 OFFLINE BUFFER - STORE AND FORWARD ===");
  Serial.println("Serial X=WiFi OFF, N=restore, Q=queue status (test only).");
  Serial.println("AUTO: soil < 30% ON, soil > 60% OFF. Button: MANUAL toggle. Serial A: AUTO.");
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setSocketTimeout(2);
  mqtt.setCallback(onMqttCommand);
  mqtt.setKeepAlive(15);
  mqtt.setBufferSize(512);
#if ESP_IDF_VERSION_MAJOR >= 6
  const bool timerWake = (esp_sleep_get_wakeup_causes() & (1UL << ESP_SLEEP_WAKEUP_TIMER)) != 0;
#else
  const bool timerWake = esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_TIMER;
#endif
  Serial.printf("[RTC] BEFORE restore | reset=%d timer=%d magic=%08lx boot=%lu count=%lu seq=%lu\r\n",
    (int)esp_reset_reason(), (int)timerWake, (unsigned long)rtcMagic,
    (unsigned long)rtcBoot, (unsigned long)rtcCount, (unsigned long)rtcSeq);
  if (!timerWake || rtcMagic != RTC_MAGIC || queueHead >= BUFFER_CAPACITY || queueSize > BUFFER_CAPACITY) {
    queueHead = queueSize = 0; droppedRecords = 0;
    rtcMagic = RTC_MAGIC; rtcBoot = rtcCount = rtcSeq = 0;
    rtcManual = rtcInhibit = false;
    if (timerWake) Serial.println("[RTC] ERROR: retained marker missing");
  }
  ++rtcBoot; wateringCount = rtcCount; telemetrySeq = rtcSeq;
  mode = rtcManual ? Mode::MANUAL : Mode::AUTO; autoInhibit = rtcInhibit;
  Serial.printf("[WAKE] %s | cycle=%lu count=%lu seq=%lu mode=%s inhibit=%d\r\n",
    timerWake ? "TIMER" : "COLD", (unsigned long)rtcBoot, (unsigned long)wateringCount,
    (unsigned long)telemetrySeq, modeName(), (int)autoInhibit);
  if (SLEEP_MODE == 1) Serial.println("[POWER] Simulation only: no hardware deep sleep or RTC retention proof.");
  awakeSince = millis();
  startWifi(millis());
  lastSensorMs = millis();
}
// Sleep only with outputs OFF. No MQTT/button response during sleep.
void servicePower() {
  unsigned long now = millis();
  if (pumpState && now - pumpSince >= MAX_PUMP_MS) {
    autoInhibit = true;
    setPump(false, "SAFETY_TIMEOUT");
    Serial.println("[POWER] Pump timeout; AUTO inhibited until soil > 60%.");
  }
  if (SLEEP_MODE == 2 || pumpState) return;
  if (now - awakeSince < ACTIVE_MIN_MS) return;
  bool ready = sentThisCycle && queueSize == 0 && mqtt.connected() && now - onlineSince >= CMD_WINDOW_MS;
  if (!ready && now - awakeSince < ACTIVE_MAX_MS) return;
  // Publish fresh final OFF state when possible, not an old snapshot.
  publishedOnce = false;
  sampleSensors();
  if (pumpState) return;
  flushTelemetry(true);
  Serial.printf("[BUFFER] BEFORE SLEEP | pending=%u dropped=%lu\r\n", (unsigned)queueSize, (unsigned long)droppedRecords);
  if (!ready) Serial.println("[POWER] Awake budget expired; delivery not guaranteed.");
  if (SLEEP_MODE == 0 && esp_sleep_enable_timer_wakeup((uint64_t)SLEEP_SEC * 1000000ULL) != ESP_OK) {
    Serial.println("[POWER] Timer setup failed; staying awake.");
    awakeSince = millis(); return;
  }
  rtcCount = wateringCount; rtcSeq = telemetrySeq;
  rtcManual = mode == Mode::MANUAL; rtcInhibit = autoInhibit;
  applyOutputs(false);
  if (SLEEP_MODE == 0 && USE_GPIO_HOLD) {
    esp_err_t r = gpio_hold_en((gpio_num_t)PIN_RELAY);
    esp_err_t l = gpio_hold_en((gpio_num_t)PIN_LED);
    if (r != ESP_OK || l != ESP_OK) {
      gpio_hold_dis((gpio_num_t)PIN_RELAY); gpio_hold_dis((gpio_num_t)PIN_LED);
      Serial.println("[POWER] GPIO hold failed; staying awake.");
      awakeSince = millis(); return;
    }
    gpio_deep_sleep_hold_en();
  }
  if (mqtt.connected()) {
    if (mqtt.publish(TOPIC_STATUS, "{\"state\":\"offline\"}", true)) mqtt.disconnect();
    else mqttTransport.stop();
  }
  mqttTransport.stop(); WiFi.disconnect(); WiFi.mode(WIFI_OFF);
  Serial.printf("[SLEEP] %s | awake_ms=%lu sleep_sec=%lu count=%lu seq=%lu mode=%s\r\n",
    SLEEP_MODE == 0 ? "DEEP" : "SIMULATED", millis() - awakeSince, (unsigned long)SLEEP_SEC,
    (unsigned long)rtcCount, (unsigned long)rtcSeq, modeName());
  Serial.flush();
  if (SLEEP_MODE == 0) esp_deep_sleep_start();
  // Fallback: CPU remains powered; retention is ordinary RAM continuity.
  const unsigned long simulatedSleepStart = millis();
  delay(SLEEP_SEC * 1000UL);
  Serial.printf("[POWER] Simulated sleep elapsed_ms=%lu (not hardware deep sleep)\r\n",
                millis() - simulatedSleepStart);
  ++rtcBoot;
  Serial.printf("[WAKE] SIMULATED | cycle=%lu count=%lu seq=%lu mode=%s\r\n",
    (unsigned long)rtcBoot, (unsigned long)wateringCount, (unsigned long)telemetrySeq, modeName());
  wifiConnecting = wifiWasOnline = ntpWaiting = ntpReported = false;
  mqttAttempted = publishedOnce = sentThisCycle = false;
  lastBtnReading = stableBtn = digitalRead(PIN_BTN); lastDebounceMs = millis();
  WiFi.mode(testOffline ? WIFI_OFF : WIFI_STA); WiFi.setAutoReconnect(false);
  awakeSince = lastSensorMs = millis(); startWifi(millis());
}
void loop() {
  handleButton();
  handleSerial();
  serviceNetwork();
  serviceMqtt();
  unsigned long now = millis();
  if (now - lastSensorMs >= SENSOR_MS) {
    lastSensorMs = now;
    sampleSensors();
  }
  flushTelemetry();
  servicePower();
}
