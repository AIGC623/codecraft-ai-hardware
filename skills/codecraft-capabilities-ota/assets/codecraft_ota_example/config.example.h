#pragma once

// Copy this file to config.h (same folder) and fill in your own values.
// Never commit config.h. For production, keep the DeviceKey in protected
// storage instead of the firmware image.

#define WIFI_SSID "YOUR_WIFI_SSID"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

// HTTPS origin of the CodeCraft API for your environment, no path and no
// trailing slash. Supplied by the user; do not guess it.
#define CODECRAFT_API_ORIGIN "https://YOUR_API_HOST"

// Device identity: 16 hexadecimal EUI characters and 32 hexadecimal DeviceKey characters.
#define DEVICE_EUI "0000000000000000"
#define DEVICE_KEY "00000000000000000000000000000000"

// OTA product: for a community app this is the application ID, in lowercase.
#define OTA_PRODUCT_KEY "your-app-id"

// Optional board revision; leave empty to omit it. Only needed when the
// product was created with a board family.
#define OTA_BOARD_REV ""

// Update check interval in milliseconds (a random +-10% jitter is added).
#define OTA_CHECK_INTERVAL_MS (6UL * 60UL * 60UL * 1000UL)
