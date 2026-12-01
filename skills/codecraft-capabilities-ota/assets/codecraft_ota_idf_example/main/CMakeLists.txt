idf_component_register(
    SRCS "codecraft_ota_example.c"
    INCLUDE_DIRS "."
    REQUIRES app_update nvs_flash esp_wifi esp_netif esp_event esp_http_client
             mbedtls cjson)
