---
name: codecraft-development-recamera-2002-cpp
description: Develop, validate, package and deliver reCamera 2002 (SG200X) C++ demos. Use for demo scaffolding, ONNX-to-.cvimodel conversion, RISC-V cross-compilation, host smoke tests, SSH deployment, authorized device evidence and scoring, and the optional host-side H.264 live viewer; reCamera Pro and firmware work use their own workflows.
---

# reCamera 2002 C++ Development

Turn a requested demo into a reproducible developer workspace: declarations
live in `demo.json`, every stage is a command, and offline stages pass before a
device is contacted. This package is an independently installable workflow. It
does not register a hardware Target or establish board-revision compatibility.
Run the commands below from this Skill's installed directory.

Supported device: reCamera 2002 (SG200X), OS >= 0.2.4. In scope: C/C++,
`.cvimodel` through TPU-MLIR/CVI, and official-wiki or custom-model demos. Out of
scope: reCamera Pro / RV1126B / RKNN use their own Skill, firmware/Buildroot
changes, and demos that need unconnected dedicated hardware. Other 2002
variants (2002w, HQ PoE, Gimbal) are unverified and must be reported `not_run`,
never as passed.

## Select the outcome and required context

Read [capability-routing.md](references/capability-routing.md) first and record
the verdict as Supported, Supported with preconditions, Blocked, or Not
supported. A documented API or an existing template does not prove the device,
model, camera arbitration or credentials are available. Keep missing
preconditions explicit; offline work may proceed without a device.

| Task | Read when selected | Deliverable |
| --- | --- | --- |
| New workspace | [Scaffold](references/tools/scaffold.md), [demo contract](references/demo-contract.md) | A generated workspace that passes offline validation |
| Cross-compile and package | [Build](references/tools/build.md), [package](references/tools/package.md) | RISC-V ELF, deterministic archive, `files.sha256` |
| Official or custom model | [Models](references/tools/fetch-models.md), [conversion](references/tools/convert.md) | Verified model artifact and separate numerical results |
| Device inventory or deployment | [Deploy](references/tools/deploy.md) | Probe report, upload/start/stop/verify results, diagnosis |
| Live viewer or parameter tuning | [Device pipeline](references/tools/device-pipeline.md), [launch](references/tools/launch.md), [serve](references/tools/serve.md) | A real `LIVE_URL` only when the pipeline is implemented |
| Evidence or quality scoring | [Evidence](references/evidence.md), [evaluation](references/evaluation.md) | Standard evidence plus a quality-gate conclusion |
| End-to-end flow | [Acceptance flow](workflows/demo-output.md), [live flow](workflows/live-demo.md) | The requested staged deliverable |

Use [doc-router.md](references/doc-router.md) for deeper lookup and
[scripts.md](references/scripts.md) for exact flags and exit codes. Load only
the selected references.

## Pipeline lanes

| Lane | Commands | Device |
| --- | --- | --- |
| Development | `new_demo` -> `validate_demo` -> `build_demo` -> `smoke_demo` -> `package_demo` | No |
| Model | `fetch_models` -> `convert_model` -> `inspect` | No |
| Acceptance | `probe_device` -> `deploy_demo` -> `capture_evidence` -> `evaluate_demo` -> `record_demo` | Yes |
| Host-side viewer | `serve_demo` -> browser view/logs/parameter tuning -> `capture_evidence --source live` | Yes |

The host-side Python code uses the 3.10+ standard library only. Model conversion
additionally needs an external TPU-MLIR environment and `onnx`; evidence capture
needs `ffmpeg` (Chrome/Chromium for WebUI screenshots); cross-compilation needs
Xuantie GCC 10.2.0 and the SG200X SDK (`SG200X_SDK_PATH`). Device stages need
SSH access; the USB direct-connect default address is `192.168.42.1`.

## Quick start

```bash
export RECAMERA_PASSWORD='<device password>'   # environment variable only

# Offline chain
python3 scripts/new_demo.py --name my_demo --task detection --out ~/reCamera_demo
python3 scripts/validate_demo.py --demo-dir ~/reCamera_demo/my_demo
python3 scripts/build_demo.py    --demo-dir ~/reCamera_demo/my_demo
python3 scripts/smoke_demo.py    --demo-dir ~/reCamera_demo/my_demo
python3 scripts/package_demo.py  --demo-dir ~/reCamera_demo/my_demo

# Authorized device stages
python3 scripts/probe_device.py --host <device-ip> --report dist/probe.json
python3 scripts/deploy_demo.py  --demo-dir ~/reCamera_demo/my_demo --host <device-ip> \
  --action install --replace
python3 scripts/deploy_demo.py  --demo-dir ~/reCamera_demo/my_demo --host <device-ip> --action verify
```

The generated workspace validates immediately and ships a host `smoke.sh`.
`--live udp` adds the UDP/H.264 transport skeleton; camera and inference code are
not generated with it.

## Implement within device boundaries

- The workspace contract is `demo.json`; its schema is
  `schemas/demo.schema.json` and all fields are documented in
  [demo-contract.md](references/demo-contract.md). Fixed device, evaluation,
  toolchain and model locks live in `configs/`; record drift with
  `probe_device.py` instead of editing the contracts in place.
- For live demos, take inference frames through `FrameRelay` from
  `live_camera.hpp`. Do not call `retrieveFrame` directly in the inference loop;
  its FIFO queue turns a slow consumer into multi-second result age.
- NPU/camera ownership belongs to `S03node-red`, `S91sscma-node` and
  `S93sscma-supervisor`. Stopping them requires explicit authorization and
  takes the device Web UI and Studio offline; restore them after testing.
- Never modify firmware, Buildroot, signatures or device identity; never stop
  `sshd`, networking or dhcp services.

## Validate offline, then touch the device

Run `validate_demo.py` in `demo` mode before building, then use `deliver` or
`publish` for the corresponding broader checks. `build_demo.py` produces a
RISC-V ELF and records toolchain/artifact hashes; the `cpp` and `cmake` modes
cover SDK-free host smoke tests. Demos that link `sscma-micro` build inside the
`sscma-example-sg200x` tree. `package_demo.py` writes a deterministic `.tar.gz`
plus `files.sha256`.

For live delivery, `launch_demo.py` performs offline validation/build/smoke,
authorized deployment, starts `serve_demo.py` in the background and prints a
`LIVE_URL`. Defaults bind `127.0.0.1` only and keep browser actions disabled.
`--bind 0.0.0.0`, `--allow-actions` and `--allow-service-stop` are separate
explicit opt-ins. If only the transport skeleton exists
(`live.implemented=false`), the UI shows a skeleton and the status is
`placeholder`; do not describe that as a working detection demo.

## Report evidence at its actual level

| Level | Produced by | Establishes |
| --- | --- | --- |
| `static` | `validate_demo.py` | Contract, structure, hash and secret checks passed |
| `offline` | `build_demo.py`, `package_demo.py` | RISC-V ELF and locked artifact hashes exist |
| `host-baseline` | Official Python/NVIDIA baseline | Baseline behavior on the fixed inputs |
| `device-upload` | `deploy_demo.py install` | Files arrived with matching SHA-256 |
| `device-run` | `deploy_demo.py start/verify` | Process started and markers matched |
| `task-quality` | `evaluate_demo.py` | Quality gate passed on the fixed input batch |

For levels not executed, write `not_run` / unverified. Never substitute a PID, a
socket, a successful upload or the existence of logs for device behavior. The
host-side live view is for observation and tuning, not evidence; use
`capture_evidence.py --source live --session <serve_demo session directory>`
when evidence must be retained. Reports follow `schemas/report.schema.json` and
separate assumptions, artifact paths, offline results, host-baseline results,
upload/install/lifecycle, delivery and task behavior.

Quality gates use the same fixed input batch, frame-aligned baseline and device
output: detection defaults to `F1 >= 0.60` plus per-class recall, other tasks to
`>= 0.60`. The dataset must provide `eval/input/manifest.json` with source,
version, license, samples, selection and cache path. A failing score is recorded
as `failed`; never record success evidence for it.

## Security and authorization

- Pass the device password only through `RECAMERA_PASSWORD`; scripts use
  OpenSSH `SSH_ASKPASS` by default (`DEMO_SSH_AUTH=sshpass` switches back).
  Never put a password, key or device address into source, argv, reports or this
  package.
- Keep the viewer on `127.0.0.1` unless LAN viewing is explicitly requested.
  There is no TLS; never expose it to the public internet. Sharing `LIVE_URL`
  shares that session's token; run `launch_demo.py --stop` when finished.
- Device writes, service stops, installation and replacement require explicit
  authorization for the named device. A successful upload or build does not
  authorize the next action.

## Knowledge base and maintenance

- `knowhubs/reCamera_KnowHub/index.md`: directory guide.
- `overview.md`: device access, services, build/deploy baseline, receiver
  recording and wiki mapping.
- `demo-records.md`: capability catalog and record format. Measured records go
  to the user data directory, never back into the installed Skill.
- `model-conversion.md`: CVI/TPU-MLIR methodology; historical results are
  `not_run` until re-verified.
- Provenance and third-party licensing: [provenance.md](references/provenance.md).

```bash
# Host conformance suite (from the repository root)
python3 -m pytest tests/skills/codecraft-development-recamera-2002-cpp -q
python3 scripts/check_knowledge.py
python3 scripts/check_knowledge.py --online
```

Skill tests live outside the installable package under
`tests/skills/codecraft-development-recamera-2002-cpp/`. After changing a
script, update its reference and the tests in the same pass. Contract changes
must cite measured on-device evidence. Keep
`templates/live-ui/vendor/LICENSE.jmuxer` when upgrading the bundled viewer.
