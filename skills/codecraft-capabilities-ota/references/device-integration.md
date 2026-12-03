# Device OTA integration

Use this reference when implementing update checks in MCU firmware or a Linux application. The device calls the public HTTPS contract directly with its existing networking stack; the Python helper in this skill is for the firmware owner's workstation, not for devices. Native runtime needs: HTTPS with certificate and hostname validation, SHA-256, a way to stage an image without overwriting the running one, and a way to confirm the new image after reboot. This reference does not establish support for any particular board. Complete implementations for ESP32-S3 and ESP32-S31 are in [the Arduino example](arduino-example.md) and [the ESP-IDF example](esp-idf-example.md).

## Inputs and authentication

The device is provisioned with three values: the HTTPS **device** API origin, its EUI and its DeviceKey. Do not guess any of them.

Owner Fleet origin and device gateway form one environment pair. EUI/DeviceKey minted on a Fleet host work only on that environment's device gateway. Do not reuse credentials burned for another origin, and do not point the device at a gateway while the owner helper provisions against a different Fleet host. Production defaults: device gateway `https://api-gateway.seeed.cc`, owner Fleet `https://codecraft-fleet.seeed.cc`. If the user supplies another pair, use only those values.

Device calls (check / download / report) use the device gateway, not the Fleet admin host. Put that gateway in firmware `CODECRAFT_API_ORIGIN`.

Obtain EUI/DeviceKey with the owner's account on a workstation (end users do not sign in). The workstation helper uses the Fleet origin (see [SKILL.md](../SKILL.md)); from this skill's root directory, after that `CODECRAFT_API_ORIGIN` and `CODECRAFT_ACCESS_TOKEN_FILE` are set to the **same** environment as the device gateway:

```sh
python3 scripts/ota.py devices provision \
  --mac DEVICE_MAC \
  --product-type PRODUCT_TYPE \
  --out /absolute/private/path/device-credentials.json
```

`DEVICE_MAC` is 12 hexadecimal characters with no separators. `PRODUCT_TYPE` must be an enabled product-type code for the environment (for example `dev-board`). The command creates a pairing code, claims once, and writes `eui` and `device_key` only to the private `--out` file; stdout never prints the DeviceKey. Put those values into device configuration (compile-time `config.h` for the examples, or protected storage). Do not invent credentials, reuse another device's key from a different environment, or put the key in URLs, logs or prompts. Public contract details are in the [owner API](api.md#device-credentials).

Every OTA request then sends:

```text
Authorization: Device <standard padded Base64 of ASCII(eui + ":" + deviceKey)>
```

Encode the hexadecimal text, not decoded bytes; use the `Device` scheme, not `Bearer`. Base64 is reversible and is not encryption. Keep credentials out of URLs, logs and telemetry. The portable C99 helper [device_auth.h](../assets/device_auth.h) builds the header value into a 76-byte caller buffer (`codecraft_device_authorization(eui, device_key, out, CODECRAFT_AUTH_HEADER_SIZE)`); it does no networking, TLS or storage. Use an accurate clock, set timeouts, bound response sizes and do not follow redirects to another origin.

All paths start with `/deviceapi/ota-services/v1`. JSON responses use `{"code":200,"msg":"success","data":...}`; accept success only when the HTTP status is 200 and `code` is 200. Authentication and access failures return their own non-200 `code`. Business `code` **11201** (message often `You have no options permission`) means the DeviceKey was rejected—usually wrong environment or stale credentials. Re-provision on the session's Fleet origin, burn the new key, keep the firmware gateway matched; do not keep calling `/check` with the old board credentials, and do not treat 11201 as a product or rollout failure.

## Check for an update

`POST /check`, JSON body:

```json
{"product_key":"PRODUCT_KEY","scope":"community","current_version":"1.2.3","board_rev":"OPTIONAL_BOARD_REVISION"}
```

`PRODUCT_KEY` and `scope` come from the firmware owner. `current_version` is `MAJOR.MINOR.PATCH`. `board_rev` is optional; when both it and the product's board family are set and they differ, no update is offered. No update: `data` is `{"update_available":false}`. HTTP 404 means the product is unavailable. An update returns `release_id`, `version`, `mandatory`, `size_bytes`, `sha256`, `content_url`, and optionally `release_notes` and `min_compatible_version`. `content_url` is a path on the same origin. The decision is made per device, so another device can receive a different answer, and it can change between checks.

## Download and verify

`GET <content_url>` with the same Authorization header. A success body is the raw image (`application/octet-stream`) with `Content-Length` and `Cache-Control: private, no-store`, with no JSON envelope. Only a full GET is supported; there is no Range or resume support. A failure before the transfer starts uses the JSON envelope; HTTP 404 means this device is not eligible or the release was removed, so stop and check again later. Do not follow redirects.

Write the image to the inactive slot or a temporary file, require that the received length equals `size_bytes`, compute SHA-256 while streaming and compare it with `sha256` before marking the image bootable. Treat early EOF, a mismatched length or a mismatched digest as a failed download. `GET /releases/{release_id}` returns the same fields as an update result, evaluated again for this device, so a device can re-validate before downloading (HTTP 404 when it is no longer eligible).

## Report the outcome

`POST /reports`, JSON body `{"release_id":"...","event":"download_ok","detail":"short text"}`. `event` is one of `download_ok`, `download_fail`, `apply_ok`, `apply_fail`; `detail` is optional and at most 256 bytes. Report `download_ok` after verification, `apply_ok` only after the new image has booted and passed the device's own health check, and a failure event with a short non-secret reason (an error code is enough). A successful report returns `{"accepted":true}`. Firmware owners read these events through the [owner API](api.md#events); do not put credentials, tokens or personal data in `detail`.

## Firmware prerequisites

- Two application slots in the partition table (a layout without them cannot receive an update) and room for the image the service will offer.
- The version is a compile-time constant in `MAJOR.MINOR.PATCH` form, identical to the version that is uploaded for that build.
- The OTA image is the application image only, not a merged factory image, bootloader or partition table.
- Prefer a bootloader with application rollback, and confirm a new image only after it has reached the service, so a broken release returns the device to the previous image.

## Behavior to implement

- Check at a modest interval that suits the product and add random jitter; never loop on errors. Treat 429 and 503 as a reason to wait longer, and do not retry a failed download in a tight loop.
- A `mandatory` release should be applied when its prerequisites hold; otherwise let the product's UX decide when. A release with `min_compatible_version` above the running version is not offered, so there is nothing to handle on the device.
- Keep the previous image until the new one confirms itself, so a failed apply can roll back. Report `apply_fail` after a rollback if the device can still reach the service.
- The report endpoint is best effort for observability. Never gate the update on its result, and never replay a report indefinitely.
