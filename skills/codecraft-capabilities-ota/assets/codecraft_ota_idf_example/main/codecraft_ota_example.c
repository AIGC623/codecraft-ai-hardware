// CodeCraft OTA client example for ESP-IDF (ESP32-S3 and ESP32-S31).
//
// Flow: connect Wi-Fi -> sync clock -> POST /check -> download the image into the
// inactive slot while computing SHA-256 -> compare with the offered digest ->
// esp_ota_end (image header check) -> set boot partition -> reboot. The new image
// is confirmed only after it reaches the service; with app rollback enabled, an
// unconfirmed image is rolled back by the bootloader.
//
// The example uses no pins and no board-specific hardware. It does not establish
// support or verification for any particular board.

#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

#include "cJSON.h"
#include "esp_app_format.h"
#include "esp_crt_bundle.h"
#include "esp_event.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_netif_sntp.h"
#include "esp_ota_ops.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "psa/crypto.h"

#include "app_version.h"
#include "config.h"
#include "device_auth.h"

#define API_BASE "/deviceapi/ota-services/v1"
#define CONTENT_PREFIX "/deviceapi/ota-services/v1/releases/"
#define MAX_RESPONSE_BYTES 4096
#define MAX_IMAGE_BYTES (16u * 1024u * 1024u)
#define HTTP_TIMEOUT_MS 20000
#define COPY_CHUNK_BYTES 4096
#define WIFI_CONNECTED_BIT BIT0
#define NVS_NAMESPACE "codecraft_ota"

static const char *TAG = "codecraft_ota";

typedef struct {
    char release_id[40];
    char version[16];
    char sha256[65];
    char content_url[256];
    uint32_t size;
} offer_t;

static char s_auth[CODECRAFT_AUTH_HEADER_SIZE];  // "Device <base64>"; never printed
static EventGroupHandle_t s_wifi_events;
static uint32_t s_failures;

// ---- Wi-Fi ----------------------------------------------------------------

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    (void)arg;
    (void)data;
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(s_wifi_events, WIFI_CONNECTED_BIT);
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        xEventGroupSetBits(s_wifi_events, WIFI_CONNECTED_BIT);
    }
}

static esp_err_t wifi_start(void)
{
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    esp_err_t err = esp_wifi_init(&init);
    if (err != ESP_OK) {
        return err;
    }
    err = esp_event_handler_instance_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event, NULL, NULL);
    if (err != ESP_OK) {
        return err;
    }
    err = esp_event_handler_instance_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL, NULL);
    if (err != ESP_OK) {
        return err;
    }
    wifi_config_t wifi = {0};
    strlcpy((char *)wifi.sta.ssid, WIFI_SSID, sizeof(wifi.sta.ssid));
    strlcpy((char *)wifi.sta.password, WIFI_PASSWORD, sizeof(wifi.sta.password));
    wifi.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;  // an empty password means open networks only
    err = esp_wifi_set_mode(WIFI_MODE_STA);
    if (err != ESP_OK) {
        return err;
    }
    err = esp_wifi_set_config(WIFI_IF_STA, &wifi);
    if (err != ESP_OK) {
        return err;
    }
    return esp_wifi_start();
}

static bool wifi_wait_connected(void)
{
    EventBits_t bits = xEventGroupWaitBits(s_wifi_events, WIFI_CONNECTED_BIT, pdFALSE, pdTRUE,
                                           pdMS_TO_TICKS(30000));
    return (bits & WIFI_CONNECTED_BIT) != 0;
}

// TLS certificate validation needs a correct clock.
static bool sync_clock(void)
{
    static bool s_started = false;
    time_t now = 0;
    time(&now);
    if (now > 1700000000) {
        return true;
    }
    if (!s_started) {
        esp_sntp_config_t config = ESP_NETIF_SNTP_DEFAULT_CONFIG("pool.ntp.org");
        if (esp_netif_sntp_init(&config) != ESP_OK) {
            return false;
        }
        s_started = true;
    }
    if (esp_netif_sntp_sync_wait(pdMS_TO_TICKS(20000)) != ESP_OK) {
        return false;
    }
    time(&now);
    return now > 1700000000;
}

// ---- HTTP helpers ---------------------------------------------------------

static esp_http_client_handle_t open_client(const char *url, esp_http_client_method_t method)
{
    esp_http_client_config_t config = {
        .url = url,
        .method = method,
        .timeout_ms = HTTP_TIMEOUT_MS,
        .crt_bundle_attach = esp_crt_bundle_attach,
        .disable_auto_redirect = true,  // never forward credentials to another location
        .keep_alive_enable = false,
    };
    esp_http_client_handle_t client = esp_http_client_init(&config);
    if (client != NULL) {
        esp_http_client_set_header(client, "Authorization", s_auth);
    }
    return client;
}

// Reads a whole response of at most max_len bytes. Returns NULL if it is larger
// or the read fails. The result is NUL-terminated and must be freed.
static char *read_bounded(esp_http_client_handle_t client, size_t max_len)
{
    char *buffer = malloc(max_len + 1);
    if (buffer == NULL) {
        return NULL;
    }
    size_t total = 0;
    while (true) {
        int n = esp_http_client_read(client, buffer + total, (int)(max_len - total));
        if (n < 0) {
            free(buffer);
            return NULL;
        }
        if (n == 0) {
            break;
        }
        total += (size_t)n;
        if (total == max_len) {
            char probe;
            if (esp_http_client_read(client, &probe, 1) != 0) {  // must be exactly at end
                free(buffer);
                return NULL;
            }
            break;
        }
    }
    buffer[total] = '\0';
    return buffer;
}

// POSTs a JSON body to an OTA API path. Returns the parsed envelope only for HTTP 200
// with a valid JSON body; the caller must cJSON_Delete it. *status is always set.
static cJSON *api_post(const char *path, cJSON *request, int *status)
{
    *status = -1;
    char url[384];
    snprintf(url, sizeof(url), "%s%s%s", CODECRAFT_API_ORIGIN, API_BASE, path);
    char *body = cJSON_PrintUnformatted(request);
    if (body == NULL) {
        return NULL;
    }
    cJSON *root = NULL;
    esp_http_client_handle_t client = open_client(url, HTTP_METHOD_POST);
    if (client != NULL) {
        esp_http_client_set_header(client, "Content-Type", "application/json");
        if (esp_http_client_open(client, (int)strlen(body)) == ESP_OK &&
            esp_http_client_write(client, body, (int)strlen(body)) >= 0 &&
            esp_http_client_fetch_headers(client) >= 0) {
            *status = esp_http_client_get_status_code(client);
            if (*status == 200) {
                char *response = read_bounded(client, MAX_RESPONSE_BYTES);
                if (response != NULL) {
                    root = cJSON_Parse(response);
                    free(response);
                }
            }
        }
        esp_http_client_close(client);
        esp_http_client_cleanup(client);
    }
    free(body);
    return root;
}

// ---- Versions and offers --------------------------------------------------

static bool parse_version(const char *text, unsigned int out[3])
{
    int consumed = 0;
    if (sscanf(text, "%u.%u.%u%n", &out[0], &out[1], &out[2], &consumed) != 3) {
        return false;
    }
    return text[consumed] == '\0';
}

static bool is_newer(const char *candidate)
{
    unsigned int a[3], b[3];
    if (!parse_version(candidate, a) || !parse_version(APP_VERSION, b)) {
        return false;
    }
    for (int i = 0; i < 3; i++) {
        if (a[i] != b[i]) {
            return a[i] > b[i];
        }
    }
    return false;
}

static bool is_hex_string(const char *text, size_t length)
{
    for (size_t i = 0; i < length; i++) {
        if (!isxdigit((unsigned char)text[i])) {
            return false;
        }
    }
    return true;
}

static bool copy_string(char *dst, size_t capacity, const cJSON *item)
{
    if (!cJSON_IsString(item) || item->valuestring == NULL) {
        return false;
    }
    if (strlen(item->valuestring) >= capacity) {
        return false;
    }
    strcpy(dst, item->valuestring);
    return true;
}

// Accepts only the fields this client needs and rejects anything out of contract.
static bool fill_offer(const cJSON *data, offer_t *offer)
{
    if (!copy_string(offer->release_id, sizeof(offer->release_id), cJSON_GetObjectItem(data, "release_id")) ||
        !copy_string(offer->version, sizeof(offer->version), cJSON_GetObjectItem(data, "version")) ||
        !copy_string(offer->sha256, sizeof(offer->sha256), cJSON_GetObjectItem(data, "sha256")) ||
        !copy_string(offer->content_url, sizeof(offer->content_url), cJSON_GetObjectItem(data, "content_url"))) {
        return false;
    }
    const cJSON *size = cJSON_GetObjectItem(data, "size_bytes");
    if (!cJSON_IsNumber(size) || size->valuedouble < 1 || size->valuedouble > MAX_IMAGE_BYTES) {
        return false;
    }
    offer->size = (uint32_t)size->valuedouble;

    size_t rid_len = strlen(offer->release_id);
    size_t url_len = strlen(offer->content_url);
    size_t prefix_len = strlen(CONTENT_PREFIX);
    return rid_len == 36 && is_newer(offer->version) && strlen(offer->sha256) == 64 &&
           is_hex_string(offer->sha256, 64) && url_len > prefix_len + 8 &&
           strncmp(offer->content_url, CONTENT_PREFIX, prefix_len) == 0 &&
           strcmp(offer->content_url + url_len - 8, "/content") == 0 &&
           strstr(offer->content_url, "..") == NULL;
}

// Returns 1 when an update is offered, 0 when there is none, -1 when the service
// did not give a valid answer.
static int check_for_update(offer_t *offer)
{
    cJSON *request = cJSON_CreateObject();
    cJSON_AddStringToObject(request, "product_key", OTA_PRODUCT_KEY);
    cJSON_AddStringToObject(request, "scope", "community");
    cJSON_AddStringToObject(request, "current_version", APP_VERSION);
    if (strlen(OTA_BOARD_REV) > 0) {
        cJSON_AddStringToObject(request, "board_rev", OTA_BOARD_REV);
    }
    int status = 0;
    cJSON *root = api_post("/check", request, &status);
    cJSON_Delete(request);
    if (root == NULL) {
        ESP_LOGW(TAG, "check failed (HTTP %d)", status);
        return -1;
    }
    int result = -1;
    const cJSON *code = cJSON_GetObjectItem(root, "code");
    const cJSON *data = cJSON_GetObjectItem(root, "data");
    if (cJSON_IsNumber(code) && code->valueint == 200 && cJSON_IsObject(data)) {
        const cJSON *available = cJSON_GetObjectItem(data, "update_available");
        if (cJSON_IsFalse(available)) {
            result = 0;
        } else if (cJSON_IsTrue(available)) {
            result = fill_offer(data, offer) ? 1 : -1;
            if (result < 0) {
                ESP_LOGW(TAG, "check returned an unusable offer; ignored");
                result = 0;  // reachable service, nothing installable
            }
        }
    }
    cJSON_Delete(root);
    return result;
}

static void send_report(const char *release_id, const char *event, const char *detail)
{
    cJSON *request = cJSON_CreateObject();
    cJSON_AddStringToObject(request, "release_id", release_id);
    cJSON_AddStringToObject(request, "event", event);
    if (detail != NULL && detail[0] != '\0') {
        cJSON_AddStringToObject(request, "detail", detail);
    }
    int status = 0;
    cJSON *root = api_post("/reports", request, &status);
    cJSON_Delete(request);
    if (root != NULL) {
        cJSON_Delete(root);
    } else {
        // Best effort: the update never depends on the result of a report.
        ESP_LOGW(TAG, "report %s failed (HTTP %d)", event, status);
    }
}

// ---- Pending update record (survives the reboot) --------------------------

static void pending_save(const char *release_id, const char *version)
{
    nvs_handle_t handle;
    if (nvs_open(NVS_NAMESPACE, NVS_READWRITE, &handle) != ESP_OK) {
        return;
    }
    nvs_set_str(handle, "rid", release_id);
    nvs_set_str(handle, "ver", version);
    nvs_commit(handle);
    nvs_close(handle);
}

// Reports apply_ok or apply_fail for the update installed before this boot.
static void report_previous_update(void)
{
    nvs_handle_t handle;
    if (nvs_open(NVS_NAMESPACE, NVS_READWRITE, &handle) != ESP_OK) {
        return;
    }
    char release_id[40] = {0};
    char version[16] = {0};
    size_t rid_len = sizeof(release_id);
    size_t ver_len = sizeof(version);
    bool pending = nvs_get_str(handle, "rid", release_id, &rid_len) == ESP_OK &&
                   nvs_get_str(handle, "ver", version, &ver_len) == ESP_OK;
    if (pending) {
        nvs_erase_key(handle, "rid");
        nvs_erase_key(handle, "ver");
        nvs_commit(handle);
    }
    nvs_close(handle);
    if (!pending) {
        return;
    }
    if (strcmp(version, APP_VERSION) == 0) {
        send_report(release_id, "apply_ok", NULL);
    } else {
        // The bootloader returned to the previous image, so the installed version is not running.
        send_report(release_id, "apply_fail", "boot_version_mismatch");
    }
}

// Cancels the bootloader's rollback only after the service has accepted this image.
static void confirm_running_image(void)
{
    const esp_partition_t *running = esp_ota_get_running_partition();
    esp_ota_img_states_t state;
    if (running != NULL && esp_ota_get_state_partition(running, &state) == ESP_OK &&
        state == ESP_OTA_IMG_PENDING_VERIFY) {
        esp_ota_mark_app_valid_cancel_rollback();
    }
}

// ---- Download and install -------------------------------------------------

static void to_hex(const uint8_t *in, size_t length, char *out)
{
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < length; i++) {
        out[2 * i] = digits[in[i] >> 4];
        out[2 * i + 1] = digits[in[i] & 0x0f];
    }
    out[2 * length] = '\0';
}

static bool download_and_install(const offer_t *offer)
{
    const esp_partition_t *target = esp_ota_get_next_update_partition(NULL);
    if (target == NULL || offer->size > target->size) {
        send_report(offer->release_id, "download_fail", "no_space");
        return false;
    }

    char url[640];
    snprintf(url, sizeof(url), "%s%s", CODECRAFT_API_ORIGIN, offer->content_url);
    esp_http_client_handle_t client = open_client(url, HTTP_METHOD_GET);
    if (client == NULL) {
        send_report(offer->release_id, "download_fail", "client_init");
        return false;
    }
    bool ok = esp_http_client_open(client, 0) == ESP_OK && esp_http_client_fetch_headers(client) >= 0 &&
              esp_http_client_get_status_code(client) == 200 &&
              esp_http_client_get_content_length(client) == (int64_t)offer->size;
    if (!ok) {
        esp_http_client_close(client);
        esp_http_client_cleanup(client);
        send_report(offer->release_id, "download_fail", "http_response");
        return false;
    }

    esp_ota_handle_t ota = 0;
    if (esp_ota_begin(target, offer->size, &ota) != ESP_OK) {
        esp_http_client_close(client);
        esp_http_client_cleanup(client);
        send_report(offer->release_id, "download_fail", "ota_begin");
        return false;
    }

    psa_hash_operation_t hash = PSA_HASH_OPERATION_INIT;
    ok = psa_hash_setup(&hash, PSA_ALG_SHA_256) == PSA_SUCCESS;
    static uint8_t chunk[COPY_CHUNK_BYTES];
    uint32_t total = 0;
    while (ok && total < offer->size) {
        size_t wanted = offer->size - total;
        if (wanted > sizeof(chunk)) {
            wanted = sizeof(chunk);
        }
        int n = esp_http_client_read(client, (char *)chunk, (int)wanted);
        if (n <= 0) {
            ok = false;
            break;
        }
        ok = esp_ota_write(ota, chunk, (size_t)n) == ESP_OK &&
             psa_hash_update(&hash, chunk, (size_t)n) == PSA_SUCCESS;
        total += (uint32_t)n;
    }

    uint8_t digest[32];
    size_t digest_len = 0;
    if (ok) {
        ok = psa_hash_finish(&hash, digest, sizeof(digest), &digest_len) == PSA_SUCCESS && digest_len == 32;
    }
    psa_hash_abort(&hash);
    esp_http_client_close(client);
    esp_http_client_cleanup(client);

    char actual[65];
    if (ok) {
        to_hex(digest, sizeof(digest), actual);
        ok = strcasecmp(actual, offer->sha256) == 0;  // the image must match the offered digest
    }
    if (!ok) {
        esp_ota_abort(ota);
        send_report(offer->release_id, "download_fail", "verify");
        return false;
    }
    // esp_ota_end checks the image header and the slot contents before the slot can boot.
    if (esp_ota_end(ota) != ESP_OK || esp_ota_set_boot_partition(target) != ESP_OK) {
        send_report(offer->release_id, "download_fail", "image_invalid");
        return false;
    }
    pending_save(offer->release_id, offer->version);
    send_report(offer->release_id, "download_ok", NULL);
    return true;
}

// ---- Scheduling -----------------------------------------------------------

static uint32_t next_delay_ms(void)
{
    uint32_t base = OTA_CHECK_INTERVAL_MS;
    if (s_failures > 0) {
        // Exponential backoff after failures, never above the normal interval.
        uint32_t shift = s_failures - 1 < 10 ? s_failures - 1 : 10;
        uint32_t backoff = 60000u << shift;
        if (backoff < base) {
            base = backoff;
        }
    }
    uint32_t jitter = base / 10;
    return jitter ? base - jitter + esp_random() % (2 * jitter) : base;
}

static void ota_task(void *arg)
{
    (void)arg;
    uint32_t wait_ms = 5000;  // first check shortly after boot
    while (true) {
        vTaskDelay(pdMS_TO_TICKS(wait_ms));
        if (!wifi_wait_connected() || !sync_clock()) {
            s_failures++;
            wait_ms = next_delay_ms();
            continue;
        }

        offer_t offer;
        memset(&offer, 0, sizeof(offer));
        int result = check_for_update(&offer);
        if (result >= 0) {
            confirm_running_image();
            report_previous_update();
            s_failures = 0;
        } else {
            s_failures++;
        }
        if (result == 1) {
            ESP_LOGI(TAG, "update %s available", offer.version);
            if (download_and_install(&offer)) {
                ESP_LOGI(TAG, "update installed, rebooting");
                vTaskDelay(pdMS_TO_TICKS(500));
                esp_restart();
            }
            s_failures++;
        }
        wait_ms = next_delay_ms();
    }
}

void app_main(void)
{
    ESP_LOGI(TAG, "CodeCraft OTA example %s", APP_VERSION);
    if (!codecraft_device_authorization(DEVICE_EUI, DEVICE_KEY, s_auth, sizeof(s_auth))) {
        ESP_LOGE(TAG, "DEVICE_EUI/DEVICE_KEY must be 16 and 32 hexadecimal characters");
        return;
    }
    if (strncmp(CODECRAFT_API_ORIGIN, "https://", 8) != 0) {
        ESP_LOGE(TAG, "CODECRAFT_API_ORIGIN must be an https:// origin");
        return;
    }

    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    ESP_ERROR_CHECK(psa_crypto_init() == PSA_SUCCESS ? ESP_OK : ESP_FAIL);

    s_wifi_events = xEventGroupCreate();
    ESP_ERROR_CHECK(wifi_start());
    xTaskCreate(ota_task, "codecraft_ota", 12288, NULL, 5, NULL);  // TLS handshake and HTTP buffers need more than the default stack
}
