// CodeCraft OTA client example for Arduino-ESP32 (ESP32-S3 and ESP32-S31).
//
// Flow: connect Wi-Fi -> sync clock -> report the result of the previous update
// -> POST /check -> download with the core's HTTPUpdate (SHA-256 verified before
// the new image is activated) -> POST /reports -> reboot. The new image is
// confirmed only after it reaches the service again; with app rollback enabled
// in the core, an unconfirmed image is rolled back by the bootloader.
//
// The sketch uses no pins and no board-specific hardware. It does not establish
// support or verification for any particular board.

#include <Arduino.h>
#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <HTTPUpdate.h>
#include <NetworkClientSecure.h>
#include <Preferences.h>
#include <WiFi.h>
#include <esp_ota_ops.h>
#include <esp_random.h>
#include <time.h>

#include "app_version.h"
#include "config.h"
#include "device_auth.h"
#include "ota_offer.h"

static const char *kApiBase = "/deviceapi/ota-services/v1";
static const char *kContentPrefix = "/deviceapi/ota-services/v1/releases/";
static const size_t kMaxResponseBytes = 16384;  // upper bound for any JSON response body
static const uint32_t kHttpTimeoutMs = 20000;

static char gAuthorization[CODECRAFT_AUTH_HEADER_SIZE];  // "Device <base64>"; never printed
static Preferences gPrefs;
static bool gConfirmed = false;  // new image confirmed (rollback cancelled)
static uint32_t gFailures = 0;

#ifdef CONFIG_APP_ROLLBACK_ENABLE
// Keep a freshly installed image "pending verify" until confirmImage() runs.
// extern "C" is required: it overrides the core's weak C symbol of the same name.
extern "C" bool verifyRollbackLater() {
  return true;
}
#endif

// Reads at most `limit` bytes from a stream, so a faulty server cannot exhaust memory.
class BoundedStream : public Stream {
 public:
  BoundedStream(Stream &source, size_t limit) : source_(source), left_(limit) {}
  int available() override { return source_.available() > 0 && left_ > 0 ? 1 : 0; }
  int read() override {
    if (left_ == 0) return -1;
    int c = source_.read();
    if (c >= 0) left_--;
    return c;
  }
  int peek() override { return left_ == 0 ? -1 : source_.peek(); }
  size_t write(uint8_t) override { return 0; }
  bool exhausted() const { return left_ == 0; }

 private:
  Stream &source_;
  size_t left_;
};

static bool parseVersion(const char *text, uint32_t out[3]) {
  char *end = nullptr;
  for (int i = 0; i < 3; i++) {
    if (*text < '0' || *text > '9') return false;
    out[i] = strtoul(text, &end, 10);
    text = end;
    if (i < 2) {
      if (*text != '.') return false;
      text++;
    }
  }
  return *text == '\0';
}

static bool isNewer(const String &candidate) {
  uint32_t a[3], b[3];
  if (!parseVersion(candidate.c_str(), a) || !parseVersion(APP_VERSION, b)) return false;
  for (int i = 0; i < 3; i++) {
    if (a[i] != b[i]) return a[i] > b[i];
  }
  return false;
}

static bool isHex64(const String &value) {
  if (value.length() != 64) return false;
  for (size_t i = 0; i < 64; i++) {
    if (!isxdigit((unsigned char)value[i])) return false;
  }
  return true;
}

static bool connectWifi() {
  if (WiFi.status() == WL_CONNECTED) return true;
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 30000) delay(250);
  return WiFi.status() == WL_CONNECTED;
}

// TLS certificate validation needs a correct clock.
static bool syncClock() {
  if (time(nullptr) > 1700000000) return true;
  configTime(0, 0, "pool.ntp.org", "time.cloudflare.com");
  uint32_t start = millis();
  while (time(nullptr) < 1700000000 && millis() - start < 20000) delay(250);
  return time(nullptr) > 1700000000;
}

static void prepareTls(NetworkClientSecure &client) {
  client.useBuiltinCACertBundle();  // Mozilla CA bundle; use setCACert() for a private CA
  client.setHandshakeTimeout(20);
}

// JSON POST to an OTA path. Fills `data` with the response "data" object and
// returns true only when HTTP status is 200 and the envelope code is 200.
static bool apiPost(const char *path, JsonDocument &request, JsonDocument &data, JsonDocument &filter, int &status) {
  NetworkClientSecure client;
  prepareTls(client);
  HTTPClient http;
  String url = String(CODECRAFT_API_ORIGIN) + kApiBase + path;
  if (!http.begin(client, url)) return false;
  http.useHTTP10(true);  // no chunked bodies
  http.setReuse(false);
  http.setTimeout(kHttpTimeoutMs);
  http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);  // never forward credentials elsewhere
  http.addHeader("Authorization", gAuthorization);
  http.addHeader("Content-Type", "application/json");
  String body;
  serializeJson(request, body);
  status = http.POST(body);
  bool ok = false;
  if (status == HTTP_CODE_OK) {
    BoundedStream bounded(http.getStream(), kMaxResponseBytes);
    JsonDocument envelope;
    DeserializationError err = deserializeJson(envelope, bounded, DeserializationOption::Filter(filter));
    ok = !err && !bounded.exhausted() && envelope["code"] == 200;
    if (ok) data.set(envelope["data"]);
  }
  http.end();
  return ok;
}

static bool checkForUpdate(Offer &offer, bool &reachable) {
  JsonDocument request, data, filter;
  request["product_key"] = OTA_PRODUCT_KEY;
  request["scope"] = "community";
  request["current_version"] = APP_VERSION;
  if (strlen(OTA_BOARD_REV) > 0) request["board_rev"] = OTA_BOARD_REV;
  filter["code"] = true;
  for (const char *key : {"update_available", "release_id", "version", "mandatory", "size_bytes", "sha256", "content_url"}) {
    filter["data"][key] = true;  // release notes and other fields are not needed on the device
  }
  int status = 0;
  bool ok = apiPost("/check", request, data, filter, status);
  reachable = ok;
  if (!ok) {
    Serial.printf("check failed (HTTP %d)\n", status);
    return false;
  }
  if (!(data["update_available"] | true)) return false;  // {"update_available":false}
  offer.releaseId = data["release_id"] | "";
  offer.version = data["version"] | "";
  offer.sha256 = data["sha256"] | "";
  offer.contentUrl = data["content_url"] | "";
  offer.size = data["size_bytes"] | 0;
  offer.mandatory = data["mandatory"] | false;
  // Validate everything the server told us before using it.
  if (offer.releaseId.length() != 36 || !isNewer(offer.version) || !isHex64(offer.sha256) || offer.size == 0 ||
      !offer.contentUrl.startsWith(kContentPrefix) || !offer.contentUrl.endsWith("/content") ||
      offer.contentUrl.indexOf("..") >= 0) {
    Serial.println("check returned an unusable offer; ignored");
    return false;
  }
  return true;
}

static void sendReport(const String &releaseId, const char *event, const String &detail) {
  JsonDocument request, data, filter;
  request["release_id"] = releaseId;
  request["event"] = event;
  if (detail.length() > 0) request["detail"] = detail.substring(0, 200);
  filter["code"] = true;
  int status = 0;
  // Best effort: the update never depends on the result of a report.
  if (!apiPost("/reports", request, data, filter, status)) Serial.printf("report %s failed (HTTP %d)\n", event, status);
}

static bool downloadAndInstall(const Offer &offer) {
  if (offer.size > ESP.getFreeSketchSpace()) {
    sendReport(offer.releaseId, "download_fail", "no_space");
    return false;
  }
  NetworkClientSecure client;
  prepareTls(client);
  HTTPClient http;
  if (!http.begin(client, String(CODECRAFT_API_ORIGIN) + offer.contentUrl)) return false;
  http.setTimeout(kHttpTimeoutMs);
  http.addHeader("Authorization", gAuthorization);
  httpUpdate.rebootOnUpdate(false);                                      // report before rebooting
  httpUpdate.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);         // content is served from the same origin
  httpUpdate.setSHA256sum(offer.sha256);                                 // image is rejected unless the digest matches
  t_httpUpdate_return result = httpUpdate.update(http, APP_VERSION);
  int error = httpUpdate.getLastError();
  http.end();
  if (result != HTTP_UPDATE_OK) {
    Serial.printf("download failed (code %d): %s\n", error, httpUpdate.getLastErrorString().c_str());
    sendReport(offer.releaseId, "download_fail", "err_" + String(error));
    return false;
  }
  // The image is written and verified; remember it so the next boot can report apply_ok.
  gPrefs.putString("rid", offer.releaseId);
  gPrefs.putString("ver", offer.version);
  sendReport(offer.releaseId, "download_ok", "");
  return true;
}

// Called once the running image has reached the service successfully.
static void confirmImage() {
  if (gConfirmed) return;
  gConfirmed = true;
#ifdef CONFIG_APP_ROLLBACK_ENABLE
  esp_ota_mark_app_valid_cancel_rollback();
#endif
}

static void reportPreviousUpdate() {
  String rid = gPrefs.getString("rid", "");
  if (rid.length() == 0) return;
  String expected = gPrefs.getString("ver", "");
  gPrefs.remove("rid");
  gPrefs.remove("ver");
  if (expected == APP_VERSION) {
    sendReport(rid, "apply_ok", "");
  } else {
    sendReport(rid, "apply_fail", "boot_version_mismatch");  // the bootloader returned to the previous image
  }
}

static uint32_t nextDelayMs() {
  uint32_t base = OTA_CHECK_INTERVAL_MS;
  if (gFailures > 0) {  // exponential backoff after failures, never above the normal interval
    uint32_t backoff = 60000UL << min<uint32_t>(gFailures - 1, 10);
    base = min(base, backoff);
  }
  uint32_t jitter = base / 10;
  return base - jitter + (jitter ? esp_random() % (2 * jitter) : 0);
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.printf("CodeCraft OTA example %s on %s\n", APP_VERSION, ESP.getChipModel());
  if (!codecraft_device_authorization(DEVICE_EUI, DEVICE_KEY, gAuthorization, sizeof(gAuthorization))) {
    Serial.println("DEVICE_EUI/DEVICE_KEY must be 16 and 32 hexadecimal characters");
    while (true) delay(1000);
  }
  if (strncmp(CODECRAFT_API_ORIGIN, "https://", 8) != 0) {
    Serial.println("CODECRAFT_API_ORIGIN must be an https:// origin");
    while (true) delay(1000);
  }
  gPrefs.begin("codecraft_ota", false);
}

void loop() {
  static uint32_t waitMs = 5000;  // first check shortly after boot
  delay(waitMs);

  if (!connectWifi() || !syncClock()) {
    gFailures++;
    waitMs = nextDelayMs();
    return;
  }
  // Application work belongs here; this example only performs updates.

  Offer offer;
  bool reachable = false;
  bool update = checkForUpdate(offer, reachable);
  if (reachable) {
    reportPreviousUpdate();  // after a successful call, so the report reaches a working service
    confirmImage();
    gFailures = 0;
  } else {
    gFailures++;
  }
  if (update) {
    Serial.printf("update %s available (mandatory=%d)\n", offer.version.c_str(), offer.mandatory);
    if (downloadAndInstall(offer)) {
      Serial.println("update installed, rebooting");
      delay(500);
      ESP.restart();
    }
    gFailures++;
  }
  waitMs = nextDelayMs();
}
