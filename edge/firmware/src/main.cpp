#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <time.h>
#include "secrets.h"
#include "SensorHAL.h"

WiFiClient net;
PubSubClient client(net);

unsigned long lastPublishMs = 0;
unsigned long seqNum = 0;
uint32_t bootId = 0;
const unsigned long PUBLISH_INTERVAL_MS = 5000;

void syncTimeNTP() {
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
  time_t now = time(nullptr);
  while (now < 1700000000) {
    delay(500);
    now = time(nullptr);
  }
}

void connectMQTT() {
  client.setServer(MQTT_BROKER_HOST, MQTT_BROKER_PORT);
  client.setBufferSize(1024);  // Prevent silent drops on >256-byte JSON packets

  while (!client.connected()) {
    if (client.connect(
            GATE_ID,
            nullptr,
            nullptr,
            MQTT_TOPIC_STATUS,
            1,
            true,
            "{\"status\":\"offline\"}")) {
      client.publish(MQTT_TOPIC_STATUS, "{\"status\":\"online\"}", true);
      Serial.println("[MQTT] Connected to broker.");
    } else {
      Serial.printf("[MQTT] Connect failed (rc=%d), retrying in 2s...\n", client.state());
      delay(2000);
    }
  }
}

void setup() {
  Serial.begin(115200);
  hal_init();

  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
  }

  syncTimeNTP();
  bootId = (uint32_t)esp_random();
  connectMQTT();
}

void loop() {
  if (!client.connected()) {
    connectMQTT();
  }
  client.loop();

  if (millis() - lastPublishMs >= PUBLISH_INTERVAL_MS) {
    lastPublishMs = millis();
    seqNum++;
    GateSensorReading r = hal_read();

    int nearFieldEst = max(0, (int)round((200 - r.queue_length_cm) / 25.0));

    JsonDocument doc;
    doc["gate_id"] = GATE_ID;
    doc["cluster"] = CLUSTER_ID;
    doc["boot_id"] = bootId;
    doc["seq"] = seqNum;
    doc["timestamp"] = (long)time(nullptr);
    doc["queue_length_cm"] = r.queue_length_cm;
    doc["queue_people_est"] = nearFieldEst;
    doc["people_passed_last_min"] = r.people_passed_last_min;
    doc["turnstile_status"] = r.turnstile_status;
    doc["screening_status"] = r.screening_status;
    doc["battery_voltage"] = 4.2;
    doc["rssi"] = WiFi.RSSI();
    doc["firmware_version"] = "0.2.0-hal";

    char payload[512];
    size_t len = serializeJson(doc, payload, sizeof(payload));
    if (len == 0 || len >= sizeof(payload)) {
      Serial.println("[ERROR] JSON serialization overflow");
      return;
    }

    if (client.publish(MQTT_TOPIC_TELEMETRY, payload)) {
      Serial.println(payload);
    } else {
      Serial.println("[ERROR] MQTT publish failed (check broker/buffer size)");
    }
  }
}