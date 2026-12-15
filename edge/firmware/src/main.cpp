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
  while (!client.connected()) {
    if (client.connect(GATE_ID, nullptr, nullptr, MQTT_TOPIC_STATUS, 1, true, "{\"status\":\"offline\"}")) {
      client.publish(MQTT_TOPIC_STATUS, "{\"status\":\"online\"}", true);
    } else {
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
  connectMQTT();
}

void loop() {
  if (!client.connected()) connectMQTT();
  client.loop();

  if (millis() - lastPublishMs >= PUBLISH_INTERVAL_MS) {
    lastPublishMs = millis();
    GateSensorReading r = hal_read();

    JsonDocument doc;
    doc["gate_id"] = GATE_ID;
    doc["cluster"] = CLUSTER_ID;
    doc["timestamp"] = (long)time(nullptr);
    doc["queue_length_cm"] = r.queue_length_cm;
    doc["queue_people_est"] = max(0, (int)round(r.queue_length_cm / 25.0));
    doc["people_passed_last_min"] = r.people_passed_last_min;
    doc["turnstile_status"] = r.turnstile_status;
    doc["screening_status"] = r.screening_status;
    doc["battery_voltage"] = 4.2;
    doc["rssi"] = WiFi.RSSI();
    doc["firmware_version"] = "0.1.0-hal";

    char payload[384];
    serializeJson(doc, payload);
    client.publish(MQTT_TOPIC_TELEMETRY, payload);
    Serial.println(payload);
  }
}