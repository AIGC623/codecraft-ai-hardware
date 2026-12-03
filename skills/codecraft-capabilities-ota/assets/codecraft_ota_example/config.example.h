#pragma once

// Copy this file to config.h (same folder) and fill in your own values.
// Never commit config.h. For production, keep the DeviceKey in protected
// storage instead of the firmware image.

#define WIFI_SSID "YOUR_WIFI_SSID"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

// Device gateway origin (DeviceKey traffic), no path, no trailing slash.
// Must match the Fleet origin that minted DEVICE_EUI / DEVICE_KEY (same environment).
// Default: https://api-gateway.seeed.cc
// Owner helper / Fleet UI use https://codecraft-fleet.seeed.cc; do not put that here.
#define CODECRAFT_API_ORIGIN "https://api-gateway.seeed.cc"

// Device identity: 16 hexadecimal EUI characters and 32 hexadecimal DeviceKey characters.
// Obtain both with: python3 scripts/ota.py devices provision --mac ... --product-type ... --out ...
// against the same environment as CODECRAFT_API_ORIGIN. Do not reuse keys from another origin.
// Copy from that private JSON; never invent credentials or commit them.
#define DEVICE_EUI "0000000000000000"
#define DEVICE_KEY "00000000000000000000000000000000"

// OTA product: for a community app this is the application ID, in lowercase.
#define OTA_PRODUCT_KEY "your-app-id"

// Optional board revision; leave empty to omit it. Only needed when the
// product was created with a board family.
#define OTA_BOARD_REV ""

// Update check interval in milliseconds (a random +-10% jitter is added).
#define OTA_CHECK_INTERVAL_MS (6UL * 60UL * 60UL * 1000UL)
