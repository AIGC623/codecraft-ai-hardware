# Provenance and third-party licensing

This package is maintained in the CodeCraft hardware repository. Its current
package version and complete file inventory live outside the installable
directory in `tools/skill_packages/recamera-2002-cpp/release.json`. The
immutable import evidence is `docs/recamera-2002-cpp-skill-import.json`.

## Original source

- Repository: [Seeed-Projects/recamera-2002-cpp-dev](https://github.com/Seeed-Projects/recamera-2002-cpp-dev)
- Imported commit: `e2f98765fa94fa68ffb5406337bbb88d788c0455`
- Source path: repository root (`SKILL.md` at the root)
- License: Apache License 2.0 (see `LICENSE`)

Reviewable adaptations made for this repository:

- Renamed the Skill to `codecraft-development-recamera-2002-cpp` to match the
  repository's development-workflow naming and install-path rule.
- Merged the source `README.md` guidance into `SKILL.md`; installable Skills do
  not carry a package README.
- Moved the pytest suite to
  `tests/skills/codecraft-development-recamera-2002-cpp/`.
- Renamed the template and knowledge-base README files so that only
  language-paired repository READMEs use the `README.md` name.
- Replaced the package `NOTICE` with this reference and kept the Apache-2.0
  `LICENSE`.

Runtime behavior, commands, contracts, templates and evidence rules are
retained from the imported source; the import record pins the original bytes.

## Upstream knowledge (wiki)

`knowhubs/reCamera_KnowHub/` distills paths, commands and original summaries
from the Seeed reCamera wiki:

- Repository: `https://github.com/Seeed-Studio/wiki-documents`
- Branch: `docusaurus-version`
- Path: `sites/en/docs/Edge/reCamera/`
- License: GPL-3.0

The package does not redistribute upstream wiki Markdown. Page paths and factual
commands are not copyrightable; any text substantially copied or adapted from
the wiki remains subject to GPL-3.0 and is not relicensed by this package's
Apache-2.0 license. Seeed Studio is the wiki copyright holder. Confirm license
compatibility with the wiki maintainers before adding substantial copied prose.

## Third-party components

- **jmuxer**: `templates/live-ui/vendor/jmuxer.min.js`, MIT; see
  `templates/live-ui/vendor/LICENSE.jmuxer`.
- **TPU-MLIR** and the `sophgo/tpuc_dev` Docker image: referenced external
  conversion tooling, not distributed; they keep their own licenses.
- **`.cvimodel` model files**: not distributed; downloaded from Seeed or
  upstream sources under their own terms and pinned by
  `configs/model-assets.lock.json`.
- **reCamera firmware / OS**: not distributed; see the device's own sources
  and license terms.

No device credentials, private keys or measured personal records are part of
this package.
