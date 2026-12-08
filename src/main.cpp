#include <Arduino.h>
#include <DHT.h>

// Bảng chân GPIO theo docs/CONTRACT.md (Nhóm N02)
constexpr uint8_t PIN_SOIL_POT = 34;  // Biến trở giả lập độ ẩm đất (ADC1)
constexpr uint8_t PIN_DHT      = 4;   // Cảm biến DHT22
constexpr uint8_t PIN_RELAY    = 26;  // Relay điều khiển bơm (Active HIGH)
constexpr uint8_t PIN_LED      = 27;  // LED báo trạng thái bơm (Active HIGH)
constexpr uint8_t PIN_BTN      = 18;  // Nút nhấn (INPUT_PULLUP, nhấn = LOW)

constexpr uint8_t DHT_TYPE = DHT22;
DHT dht(PIN_DHT, DHT_TYPE);

bool pumpState = false;
int lastBtnReading = HIGH;
unsigned long lastDebounceMs = 0;
unsigned long lastSensorMs = 0;

void applyOutputs(bool on) {
  digitalWrite(PIN_RELAY, on ? HIGH : LOW);
  digitalWrite(PIN_LED, on ? HIGH : LOW);
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_RELAY, OUTPUT);
  pinMode(PIN_LED, OUTPUT);
  pinMode(PIN_BTN, INPUT_PULLUP);
  applyOutputs(false);

  dht.begin();
  Serial.println("\r\n=== CE339 N02 - HARDWARE TEST ===");
  Serial.println("Nhan nut (GPIO18) de bat/tat Relay & LED.");
}

void loop() {
  // 1. Kiểm tra nút nhấn (chống dội phím 50 ms)
  int reading = digitalRead(PIN_BTN);
  if (reading != lastBtnReading) {
    lastDebounceMs = millis();
    lastBtnReading = reading;
  }
  if ((millis() - lastDebounceMs) > 50) {
    static int stableBtn = HIGH;
    if (reading != stableBtn) {
      stableBtn = reading;
      if (stableBtn == LOW) {
        pumpState = !pumpState;
        applyOutputs(pumpState);
        Serial.printf("[BTN] Pump/LED -> %s\r\n", pumpState ? "ON" : "OFF");
      }
    }
  }

  // 2. Đọc biến trở & DHT22 mỗi 2 giây
  if (millis() - lastSensorMs >= 2000) {
    lastSensorMs = millis();

    int rawSoil = analogRead(PIN_SOIL_POT);
    float soilPct = (rawSoil / 4095.0f) * 100.0f;
    float temp = dht.readTemperature();
    float hum = dht.readHumidity();

    Serial.printf("[SENSOR] Soil: %.1f%% (raw=%d) | ", soilPct, rawSoil);
    if (isnan(temp) || isnan(hum)) {
      Serial.println("DHT22: Loi doc du lieu!");
    } else {
      Serial.printf("Temp: %.1f C | Hum: %.1f%% | Pump: %s\r\n",
                    temp, hum, pumpState ? "ON" : "OFF");
    }
  }
}
