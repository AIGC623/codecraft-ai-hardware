---
name: codecraft-capabilities-ota
description: Manage your own CodeCraft community OTA firmware (products, versions, staged rollout, upgrade events) with your account access token, and integrate device-side update check, download and reporting, including complete Arduino-ESP32 and ESP-IDF examples for ESP32-S3 and ESP32-S31. Use to publish or query firmware versions and upgrade logs; not for USB/serial flashing, internal products, or other users' firmware.
metadata:
  version: "1.1.1"
  api-version: "v1"
---

# CodeCraft OTA

## Roles

- **Firmware owner (workstation or Agent):** creates community products, uploads and publishes versions, controls the rollout, and reads upgrade events for your own releases. Authenticated with your CodeCraft account access token. Use the helper below and the [owner API](references/api.md). The same account provisions each device's EUI/DeviceKey (end users do not need to sign in).
- **Device (MCU or Linux):** checks for an update, downloads the image, verifies it and reports the result. Authenticated with the device's own EUI/DeviceKey. Read [device integration](references/device-integration.md); the helper script is not a device runtime.

Installing this skill grants no access. Run only the operations the user asked for. Publishing, promoting, yanking, rollout changes and deletions affect devices in the field: obtain the user's explicit approval for each of them, then add `--confirm`.

## Device credentials (required before OTA)

Community OTA check/download/report always uses Device auth. There is no anonymous path. The owner account mints credentials once per device and burns them into the firmware or protected storage; the person flashing the board does not need a separate CodeCraft login.

**Environment pair (mandatory).** Owner Fleet origin and device gateway are one matched pair. Credentials minted on a Fleet origin authenticate only against that environment's device gateway. Never mix: do not burn a board's existing EUI/DeviceKey from another origin into firmware that talks to a different device gateway, and do not point a device at a gateway while provisioning against a different Fleet host. Production defaults: owner helper `https://codecraft-fleet.seeed.cc`, device firmware `https://api-gateway.seeed.cc`. If the user names another Fleet origin (for example a test Fleet host), use only that value for every owner/provision call in the session, and set the device `CODECRAFT_API_ORIGIN` only to the matching device gateway the user supplies for that same environment—never keep production credentials or the production device gateway.

Inputs the user must provide (do not invent them): the device MAC (12 hex characters, no separators), an enabled `product_type` code (for example `dev-board`), a private output path for the credentials file, and—when not using the production pair—both the Fleet origin and the device gateway for that environment.

```sh
python3 scripts/ota.py devices provision \
  --mac DEVICE_MAC \
  --product-type PRODUCT_TYPE \
  --out /absolute/private/path/device-credentials.json
```

Stdout returns `eui`, `mac`, `product_type`, `binding_id` and `credentials_file` only. The DeviceKey is written solely into that private JSON file (`chmod 600`, never commit it, never paste it into prompts). Copy `eui` / `device_key` into the device `config.h` (or NVS); set the device `CODECRAFT_API_ORIGIN` to the device gateway of the **same** environment used for `devices provision` (production default `https://api-gateway.seeed.cc`)—not the Fleet host used by this helper. Keep the credentials file offline. Same owner + same MAC while still bound on **that** Fleet origin reuses the EUI and rotates the DeviceKey.

When `/check` (or download/report) returns business `code` **11201** (often `You have no options permission`) or another Device-auth rejection: the DeviceKey is rejected. Typical cause is credentials from a different environment or a stale key. Stop retrying with the board's old EUI/DeviceKey. Re-run `devices provision` against the Fleet origin configured for this session, burn the new credentials, and keep the firmware device gateway matched to that origin. Do not invent hosts or invent a new MAC to bypass this.

List devices already bound to the account (for staged rollout allow lists):

```sh
python3 scripts/ota.py devices list
python3 scripts/ota.py devices pairing-code
```

`pairing-code` alone is only for a device-side claim UX; prefer `devices provision` on the workstation when burning credentials.

## Firmware requirements

A device can only update over the air if its firmware carries an update client, a version constant and flash with two application slots. For ESP32-S3 and ESP32-S31 use the complete examples: [Arduino OTA example](references/arduino-example.md) (`assets/codecraft_ota_example/`) and [ESP-IDF OTA example](references/esp-idf-example.md) (`assets/codecraft_ota_idf_example/`). For other stacks, follow [device integration](references/device-integration.md). Build the application image with the version already set, and keep the matching `--version` in mind when uploading.

## Setup for the owner helper

Requires Python 3.10+ and the standard library only. Run commands from this installed skill's root directory (the directory containing this `SKILL.md` and `scripts/`), in a POSIX shell. On Windows, use WSL.

Two inputs are provided by the user; the helper does not discover, create or refresh them:

- `CODECRAFT_API_ORIGIN`: HTTPS origin without a path (HTTP only on loopback). Default `https://codecraft-fleet.seeed.cc` — same host as the CodeCraft Fleet admin UI (user Bearer → `/deviceapi/ota-services/v1/*` and `/deviceapi/device-management/v1/bindings*`). If the user supplies another origin, use only that value; do not invent hosts. Do not point this helper at `api-gateway` (device DeviceKey traffic only).
- `CODECRAFT_ACCESS_TOKEN_FILE`: absolute path of a private file that contains only your CodeCraft account access token. Restrict it with `chmod 600`, keep it out of version control, and never place the token in prompts, command lines or URLs.

Check that both are configured without printing the token:

```sh
export CODECRAFT_API_ORIGIN="${CODECRAFT_API_ORIGIN:-https://codecraft-fleet.seeed.cc}"
test -r "${CODECRAFT_ACCESS_TOKEN_FILE:?Set CODECRAFT_ACCESS_TOKEN_FILE to your private token file}"
```

The helper only talks to the configured origin, rejects redirects, never retries, and prints JSON on success. A nonzero exit means failure; report stderr and do not repeat a write until you have queried the current state.

## Query

Uppercase words below are values to replace; they are not literal arguments. Run only the commands the task needs.

```sh
python3 scripts/ota.py products list
python3 scripts/ota.py releases list --product-key PRODUCT_KEY
python3 scripts/ota.py rollout get --release-id RELEASE_ID
python3 scripts/ota.py rollout devices-list --release-id RELEASE_ID
python3 scripts/ota.py events --release-id RELEASE_ID
python3 scripts/ota.py events --eui DEVICE_EUI
```

Lists accept `--limit` (1–100) and `--cursor` (the `next_cursor` of the previous page). `events` also accepts `--event` with one of `check`, `download_ok`, `download_fail`, `apply_ok`, `apply_fail`. Events are limited to your own releases and are kept for a limited period.

## Publish a version

Follow the order below. Each step is a separate authorized operation; do not run alternatives together.

1. Create the product once. For an app published to the community, `PRODUCT_KEY` is that application's ID (lowercase letters, digits, `.`, `_`, `-`). Use the ID of the app the user published; do not invent one. If the product already exists, creation returns HTTP 409 and you can continue with `releases list`:

   ```sh
   python3 scripts/ota.py products create --key PRODUCT_KEY --name "PRODUCT NAME"
   ```

2. Choose the next version with the helper instead of computing it by hand. It scans every release of the product (all statuses, all pages) and compares versions numerically, so `1.0.10` is higher than `1.0.9`. A product with no releases starts at `1.0.0`. Use `--bump minor` or `--bump major` only when the user asks:

   ```sh
   python3 scripts/ota.py releases next-version --product-key PRODUCT_KEY
   ```

   Devices update only to higher versions, so `1.0.1` follows `1.0.0` and `1.0.2` follows `1.0.1`. The version compiled into the firmware must equal the uploaded `--version`, because devices send their built-in version as `current_version`. Set it in the firmware first, then build. The upload command refuses a version that is not higher than the existing ones (`--allow-lower-version` exists only for a deliberate backport).

3. Upload the image as a draft. The client computes the SHA-256 itself. `--file` is the application image of the firmware (not a merged factory image, bootloader or partition table), up to 16 MiB:

   ```sh
   python3 scripts/ota.py releases upload --product-key PRODUCT_KEY --file FIRMWARE_FILE --version VERSION --notes "RELEASE NOTES"
   ```

   Optional: `--min-compatible-version` (devices below it are not offered this release) and `--mandatory`. A draft reaches no device. Its rollout starts as an empty allow list, so even after publishing, no device receives it until the rollout is widened.

4. Publish, then choose who receives it, after the user approves. For automatic upgrade of all devices (for example `1.0.0` to `1.0.1`, later `1.0.2`), publish and then promote:

   ```sh
   python3 scripts/ota.py releases publish --release-id RELEASE_ID --confirm
   python3 scripts/ota.py releases promote --release-id RELEASE_ID --confirm
   ```

   A promoted (full) release is offered to every eligible device running a lower version; a device on `1.0.0` is offered the highest full version, so it may skip intermediate versions. Promote the current release before publishing the next staged one, because only one staged (non-full) release can be published at a time. For a limited rollout, add devices bound to your account to the allow list (`rollout devices-add --release-id RELEASE_ID --kind allow --eui DEVICE_EUI --confirm`) or use `rollout set --release-id RELEASE_ID --mode percent --percent N --confirm` before publishing, and promote later. A `deny` entry always wins.

5. Observe the result with `events --release-id RELEASE_ID`. Stop distribution with `releases yank --release-id RELEASE_ID --confirm`; yanking stops new offers but does not roll back devices that already updated.

Only drafts can be deleted with `releases delete`; a product can be deleted only when it has no releases (`products delete --key PRODUCT_KEY --confirm`). Use `products update --key PRODUCT_KEY --status disabled --confirm` to stop offering a product.

## Limits and failure handling

- One non-full published release per product at a time; a duplicate version, an invalid state change or a second staged release returns HTTP 409.
- Community uploads have a small daily limit; HTTP 429 means it is exhausted. Do not create new accounts or products to bypass it.
- A timeout or interrupted upload can still have created the draft: list releases before uploading again. No command retries automatically.
- Device `/check` with `code` 11201 (or equivalent Device-auth failure) is not a missing product or rollout problem: fix the environment pair and re-provision as above. Do not keep calling `/check` with the previous board credentials, and do not treat it as a publish/rollout issue.
- Do not claim a device updated until `apply_ok` appears in its events. A published release is not proof that any device installed it, and this skill does not establish hardware support for a board.
- The service chooses what is offered to each device. There are no model, provider, endpoint or routing options.
