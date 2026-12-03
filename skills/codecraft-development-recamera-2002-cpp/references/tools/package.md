# Packaging: `package_demo.py`

Produces a distributable deterministic archive.

```bash
python3 scripts/package_demo.py --demo-dir <dir>
python3 scripts/package_demo.py --demo-dir <dir> --mode publish
python3 scripts/package_demo.py --demo-dir <dir> --out /tmp/dist
```

## Prerequisites

- The `deliver` tier of `validate_demo.py` (the `publish` tier is stricter) must pass.
- All build kinds must go through `build_demo.py` first; the archive includes `dist/<binary>`.

## Archive contents

```text
<name>-<version>/
├── demo.json
├── README.md
├── src/...
├── models/...              # if present
├── eval/input/manifest.json
├── build-report.json       # if present
├── dist/<binary>
└── files.sha256
```

The package selects source, header and library inputs from declared build directories. It also includes the declared model,
runtime files, smoke script and fixtures, and evaluation input, labels and
reference files. Declare additional handoff assets in `package.files` as
workspace-relative file paths. A source directory of `.` includes source and
build-script files. Private files, hidden paths, build caches and other
workspace contents are excluded. Declared private files and symlinks fail the package check.

## Determinism

- Entries sorted by path.
- File timestamps fixed to 0, uid/gid 0, uname/gname empty.
- gzip mtime 0.
- Repackaging the same inputs yields the same `.tar.gz` SHA-256 (measured).

`build-report.json` contains `generated_at`, so repackaging after a rebuild changes the hash; this is expected.

## Report

`dist/package-report.json` uses the six-stage structure: `static` and `offline` are `passed`,
the three device stages are `not_run`. The archive path, SHA-256, size, and per-file manifest all go into the report.

## Extra requirements for the publish tier

- `README.md` must exist.
- When a `model` is declared it must carry `model.conversion` provenance.
- Adding `LICENSE` is recommended (missing is only a warning).
- The version should not still be `1.0.0`/`0.0.0` (warning).
