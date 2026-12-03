# Arduino OTA example (ESP32-S3 and ESP32-S31)

`assets/codecraft_ota_example/` is a complete Arduino sketch that checks for, downloads, verifies and installs releases published with this skill. One source builds for both chips; it uses no pins and no board-specific hardware. Build results below are compile-only: the example has not been run on any board, and it does not establish support for a particular board or module.

## What it uses

- The Arduino-ESP32 core's own OTA libraries: `HTTPUpdate` and `Update` for download and flashing, `NetworkClientSecure` for TLS with the core's built-in CA bundle, `Preferences` for the pending-update record. No other OTA library is needed.
- `ArduinoJson` for the small JSON bodies of `/check` and `/reports`.
- [device_auth.h](../assets/device_auth.h) (copied unchanged into the sketch folder) for the `Authorization: Device` header.

## Requirements

- Arduino CLI with the Espressif core **4.0.0**, which is the first stable core with ESP32-S31 support. ESP32-S3 is also supported by the core. Pin exactly this version for reproducible builds.
- A module whose flash holds two application slots. The core's `default` partition table does; `no_ota`, `noota_*` and `huge_app` schemes do not and cannot receive OTA.
- A device that is provisioned with the API origin, EUI and DeviceKey from `devices provision` (see [device integration](device-integration.md)), and a product whose key matches `OTA_PRODUCT_KEY`.

## Setup

Run from this installed skill's root directory in a POSIX shell. The first two lines register Espressif's official board index and install the pinned core and library.

```sh
arduino-cli core update-index --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core install esp32:esp32@4.0.0 --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli lib install --no-deps ArduinoJson@7.4.3
```

Create the private configuration. These are user-provided inputs, not runnable values: edit `config.h` to set Wi-Fi, the HTTPS API origin, `DEVICE_EUI`, `DEVICE_KEY` and `OTA_PRODUCT_KEY`. Get EUI/DeviceKey with `python3 scripts/ota.py devices provision`. Do not commit `config.h`.

```sh
cd assets/codecraft_ota_example
cp config.example.h config.h
```

## Build

Pick the command for your chip. The output directory contains the files for the first serial flash and the OTA image.

```sh
arduino-cli compile --fqbn esp32:esp32:esp32s3 --output-dir build .
arduino-cli compile --fqbn esp32:esp32:esp32s31 --output-dir build .
```

The defaults assume 4 MB flash with a 1.2 MB application slot, and the board definitions list those as software defaults, not as a statement about your module. Select the real flash size and a matching partition scheme through the FQBN options, for example `esp32:esp32:esp32s3:FlashSize=8M,PartitionScheme=default_8MB`. The example is large because it carries TLS and the CA bundle; leave headroom for your own code.

Measured with core 4.0.0 on a build host (compile only):

| Chip | FQBN | Image size | Share of the default 1,310,720-byte slot |
|---|---|---|---|
| ESP32-S3 | `esp32:esp32:esp32s3` | 1,189,004 bytes | 90% |
| ESP32-S31 | `esp32:esp32:esp32s31` | 1,269,000 bytes | 96% |

Flash the device once over serial with your normal Arduino upload. Later versions are delivered over the air.

## Publish a new version

1. Increase `APP_VERSION` in `app_version.h` (for example `1.0.0` to `1.0.1`) and rebuild.
2. Upload **`build/codecraft_ota_example.ino.bin`**. This is the application image. Do not upload the `.merged.bin`, the bootloader or the partition table: they are not application images and the device cannot boot them.
3. From the skill root, get the next version, upload, publish and promote as described in [SKILL.md](../SKILL.md). The uploaded `--version` must equal `APP_VERSION` in that build; the helper refuses a version that is not higher than the existing ones.

## Behavior

| Step | Behavior |
|---|---|
| Boot | Connects to Wi-Fi, sets the clock over NTP (TLS needs it), then calls `/check` after a few seconds and every `OTA_CHECK_INTERVAL_MS` (6 hours by default, plus-minus 10% jitter). Failures back off exponentially up to that interval. |
| Offer | The offer is used only when its version is higher than `APP_VERSION`, the digest is 64 hexadecimal characters, the size fits the free slot and `content_url` is the expected path on the same origin. Nothing else from the server is trusted. |
| Download | Core `HTTPUpdate` downloads without following redirects and passes the offered SHA-256 to `Update`; an image with a different digest is never activated. The authentication header is sent only to the configured origin. |
| Report | `download_ok` or `download_fail` is reported before rebooting; reports are best effort and never block the update. |
| Confirm | After rebooting, the new image reports `apply_ok` and cancels the bootloader's rollback only once it has reached the service. If it never does, the core's rollback support returns the device to the previous image, and the old image reports `apply_fail` with `boot_version_mismatch`. |

Rollback depends on the core's precompiled bootloader being flashed over serial; OTA does not replace the bootloader. The core's precompiled libraries for both chips enable app rollback.

## Limits and notes

- `HTTPUpdate` adds identification headers to the download request (the device's MAC addresses, chip size, running image digest and SDK version). They are not credentials, but they are sent to the configured origin on every update download.
- `useBuiltinCACertBundle()` links the Mozilla CA bundle (about 70 KB). Use `setCACert()` with one PEM if your origin needs a specific CA or you need the space.
- Keep `DEVICE_KEY` out of source control and, in production, in protected storage rather than in the image. Do not print it or the generated header.
- The check interval is a firmware choice. Releases are chosen per device by the service, so two devices may see different answers.
- The example does not implement bootloader updates, signed or encrypted images, or Wi-Fi provisioning.
