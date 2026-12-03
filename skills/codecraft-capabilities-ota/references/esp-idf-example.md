# ESP-IDF OTA example (ESP32-S3 and ESP32-S31)

`assets/codecraft_ota_idf_example/` is a complete ESP-IDF project that checks for, downloads, verifies and installs releases published with this skill. One source builds for both chips; it uses no pins and no board-specific hardware. The results below are compile-only: the example has not been run on any board or against the live service, and it does not establish support for a particular board or module.

## What it uses

- ESP-IDF **v6.1** with its own components: `esp_http_client` with the built-in certificate bundle for TLS, `esp_ota_ops` for the inactive slot, `psa/crypto` for SHA-256, `nvs_flash` for the pending-update record, and `esp_netif_sntp` for the clock.
- `cJSON` from the Espressif component registry (`espressif/cjson` 1.7.19), pinned in `dependencies.lock`. The first build needs network access to `components.espressif.com`.
- [device_auth.h](../assets/codecraft_ota_idf_example/main/device_auth.h) (a copy of the shared header) for the `Authorization: Device` header.

The download is written by the example itself rather than by `esp_https_ota`, because the SHA-256 from `/check` must be checked before the slot can boot.

## Requirements

- ESP-IDF v6.1 installed and its environment exported (`export.sh`). Set `IDF_PATH` to that installation's `esp-idf` directory.
- ESP32-S3 builds directly. ESP32-S31 is marked "preview" in ESP-IDF 6.1, so its commands need the `--preview` option.
- Flash of at least 8 MB. The `partitions.csv` provides two 3 MB application slots (`ota_0`, `ota_1`) and no factory slot. A table without two OTA slots cannot receive an update.

## Setup

Run from this installed skill's root directory in a POSIX shell. These are user-provided inputs, not runnable values: edit `main/config.h` to set Wi-Fi, the HTTPS API origin, `DEVICE_EUI`, `DEVICE_KEY` and `OTA_PRODUCT_KEY`. Get EUI/DeviceKey with `python3 scripts/ota.py devices provision` (see [device integration](device-integration.md)). Do not commit `config.h`.

```sh
. "$IDF_PATH/export.sh"
cd assets/codecraft_ota_idf_example
cp main/config.example.h main/config.h
```

## Build

```sh
idf.py set-target esp32s3 && idf.py build
idf.py --preview set-target esp32s31 && idf.py --preview build
```

Use a separate build directory for each chip (`idf.py -B build-s31 ...`), or run `idf.py fullclean` before switching targets.

Measured with ESP-IDF v6.1 on a build host (compile only):

| Chip | Image size | Share of a 3 MB slot |
|---|---|---|
| ESP32-S3 | 1,000,256 bytes | 32% |
| ESP32-S31 | 1,125,664 bytes | 36% |

Flash the first image once over serial (`idf.py -p PORT flash`, with the port supplied by the user). Later versions are delivered over the air.

## Publish a new version

1. Increase `APP_VERSION` in `main/app_version.h` (for example `1.0.0` to `1.0.1`) and rebuild.
2. Upload **`build/codecraft_ota_example.bin`**, the application image. Do not upload the bootloader, the partition table or `ota_data_initial.bin`.
3. From the skill root, get the next version, upload, publish and promote as described in [SKILL.md](../SKILL.md). The uploaded `--version` must equal `APP_VERSION` in that build.

## Behavior

| Step | Behavior |
|---|---|
| Boot | Starts Wi-Fi, syncs the clock over SNTP (TLS needs it), then calls `/check` after a few seconds and every `OTA_CHECK_INTERVAL_MS` (6 hours by default, plus-minus 10% jitter). Failures back off exponentially up to that interval. |
| Offer | Used only when the version is higher than `APP_VERSION`, the digest is 64 hexadecimal characters, the size fits the target slot, and `content_url` is the expected path on the same origin. Nothing else from the server is trusted. |
| Download | Reads the image in 4 KB chunks into the inactive slot while hashing it with SHA-256. Redirects are disabled, the length must equal `size_bytes`, and the digest must match before `esp_ota_end` and `esp_ota_set_boot_partition` run. A mismatch aborts the write and the running image is untouched. |
| Report | `download_ok` or `download_fail` is reported before rebooting. Reports are best effort and never block the update. |
| Confirm | After rebooting, the new image reports `apply_ok` and cancels the rollback only once `/check` has been answered by the service. If the service is never reached, the bootloader returns the device to the previous image, and that image reports `apply_fail` with `boot_version_mismatch`. |

Rollback depends on `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y`, which `sdkconfig.defaults` sets. It is a bootloader feature: the image must be flashed with that configuration.

## Limits and notes

- Sending a report or check to the service is required before the new image is confirmed. A device that updates but then loses connectivity rolls back on its next reset. This is intentional, but it means a service outage right after an update can roll a device back.
- The example trusts the full Mozilla CA bundle (`CONFIG_MBEDTLS_CERTIFICATE_BUNDLE_DEFAULT_FULL`). Narrow it in `sdkconfig.defaults` if your origin uses a known CA.
- Keep `DEVICE_KEY` out of source control and, in production, in protected storage rather than in the image. The example does not print the header or the key.
- The check interval is a firmware choice. Releases are chosen per device by the service, so two devices may see different answers.
- The example does not implement bootloader updates, signed or encrypted images, secure boot, or Wi-Fi provisioning. Images are not signed; the device relies on the service-provided SHA-256 and TLS.
- The `dependencies.lock` was generated on this host; re-run `idf.py build` to refresh it if the registry changes.
