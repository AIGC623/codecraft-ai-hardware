"""Artifact helpers: toolchain discovery and deterministic packaging."""

from __future__ import annotations

import gzip
import hashlib
import io
import os
import shutil
import tarfile
from pathlib import Path
from typing import Iterable

TOOLCHAIN_GLOBS = (
    "host-tools/gcc/riscv64-linux-musl-x86_64/bin",
    "host-tools/gcc/riscv64-linux-musl-x86_64/bin64",
    "osdrv/tools/board/gcc/riscv64-linux-musl-x86_64/bin",
)
COMPILERS = {
    "c": ("riscv64-unknown-linux-musl-gcc", "riscv64-linux-musl-gcc"),
    "cxx": ("riscv64-unknown-linux-musl-g++", "riscv64-linux-musl-g++"),
}


def find_toolchain(explicit: str | None, sdk_root: Path | None) -> tuple[Path | None, Path | None]:
    """Resolve the RISC-V musl toolchain bin directory.

    Order: explicit -> TOOLCHAIN_BIN -> SDK paths -> ~/host-tools -> PATH.
    """
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env_bin = os.environ.get("TOOLCHAIN_BIN")
    if env_bin:
        candidates.append(Path(env_bin).expanduser())
    if sdk_root:
        for rel in TOOLCHAIN_GLOBS:
            candidates.append(sdk_root / rel)
    candidates.append(Path.home() / "host-tools/gcc/riscv64-linux-musl-x86_64/bin")
    for cand in candidates:
        if cand.is_dir() and any((cand / name).is_file() for names in COMPILERS.values() for name in names):
            return cand, None
    for names in COMPILERS.values():
        for name in names:
            found = shutil.which(name)
            if found:
                return Path(found).parent, None
    return None, Path("RISC-V musl toolchain not found; use --toolchain-bin or TOOLCHAIN_BIN")


def compiler_path(toolchain_bin: Path, kind: str) -> Path:
    for name in COMPILERS[kind]:
        candidate = toolchain_bin / name
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"{COMPILERS[kind][0]} not found in {toolchain_bin}")


def _tarinfo(name: str, mode: int, size: int) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size = size
    info.mode = mode
    info.mtime = 0
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    return info


def deterministic_tar(
    files: Iterable[tuple[Path, str]],
    out_path: Path,
    root_name: str,
    executable_suffixes: tuple[str, ...] = (),
) -> list[dict[str, object]]:
    """Create a reproducible .tar.gz.

    ``files`` yields ``(source, archive-relative-path)``. Entries are sorted,
    timestamps/owners are fixed, and gzip mtime is zero, so two runs over the
    same content produce the same bytes.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    entries = sorted(files, key=lambda item: item[1])
    manifest: list[dict[str, object]] = []

    with open(out_path, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
                root = _tarinfo(root_name.rstrip("/") + "/", 0o755, 0)
                root.type = tarfile.DIRTYPE
                tar.addfile(root)
                for source, rel in entries:
                    source = Path(source)
                    data = source.read_bytes()
                    mode = 0o755 if rel.endswith(executable_suffixes) else 0o644
                    info = _tarinfo(f"{root_name}/{rel}", mode, len(data))
                    tar.addfile(info, io.BytesIO(data))
                    manifest.append({"path": rel, "size": len(data),
                                     "sha256": hashlib.sha256(data).hexdigest()})
    return manifest


def package_files(demo_dir: Path, manifest: dict, binary_rel: str | None) -> list[tuple[Path, str]]:
    """Collect the payload for an installable demo archive.

    Sources are included so the archive doubles as a developer handoff. Build
    outputs, evaluation results, caches and VCS data are excluded.
    """
    root = Path(demo_dir).resolve()
    build = manifest.get("build", {})
    default_source = "." if build.get("kind") in ("cpp", "cmake") else "src"
    source_dir = Path(build.get("source_dir", default_source))
    smoke = manifest.get("smoke") or {}
    model = manifest.get("model") or {}
    files: dict[str, Path] = {}
    source_suffixes = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".inc",
                       ".s", ".ld", ".cmake", ".mk", ".py", ".sh", ".inl", ".tcc", ".in"}
    reserved = {"files.sha256", "build-report.json"}
    ignored = {"build", "dist", "__pycache__"}

    def relative(path: Path) -> Path:
        if path.is_absolute():
            raise ValueError(f"absolute package path: {path}")
        source = root / path
        normal = Path(os.path.normpath(source))
        if not normal.is_relative_to(root) or source.resolve() != normal:
            raise ValueError(f"package path escapes the workspace or uses a symlink: {path}")
        return normal.relative_to(root)

    def collect(path: Path, *, declared: bool = False) -> None:
        rel = relative(path)
        name = rel.name.lower()
        private = (any(part.startswith(".") for part in rel.parts)
                   or name in {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}
                   or rel.suffix.lower() in {".pem", ".key", ".p12", ".pfx"})
        if private or rel.as_posix() in reserved:
            if declared:
                raise ValueError(f"private or reserved package file: {rel}")
            return
        src = root / rel
        if not src.is_file():
            raise ValueError(f"declared package file is missing: {rel}")
        files[rel.as_posix()] = src

    for name in ("demo.json", "README.md", "LICENSE", "NOTICE", "LIVE.md", "smoke.sh", "build.sh"):
        if (root / name).is_file():
            collect(Path(name))

    source_trees = {source_dir, Path("src"), *(source_dir / path for path in build.get("include_dirs", []))}
    library_trees = {source_dir / path for path in build.get("lib_dirs", [])}
    evidence_trees = {Path("eval/input"), Path("eval/labels"), Path("eval/reference")}
    for tree in source_trees | library_trees | evidence_trees:
        directory = relative(tree)
        for item in (root / directory).rglob("*"):
            rel = item.relative_to(root)
            if any(part in ignored or part.startswith(".") for part in rel.parts):
                continue
            if rel.parts[0] == "eval" and tree not in evidence_trees:
                continue
            is_source = rel.suffix.lower() in source_suffixes or rel.name in {"CMakeLists.txt", "Makefile"}
            is_library = rel.suffix.lower() in {".a", ".o", ".so"} or ".so." in rel.name
            if tree not in evidence_trees and not (is_source or (tree in library_trees and is_library)):
                continue
            if item.is_symlink():
                raise ValueError(f"package source is a symlink: {rel}")
            if item.is_file():
                collect(rel)

    declared = [source_dir / path for path in build.get("sources", [])]
    declared += [Path(path) for path in (*manifest.get("runtime", {}).get("files", []),
                                        *smoke.get("fixtures", []), *manifest.get("package", {}).get("files", []))]
    for path in (build.get("artifact"), build.get("script"), model.get("file"), binary_rel):
        if path:
            declared.append(Path(path))
    for argument in smoke.get("command", []):
        path = Path(argument)
        if not path.is_absolute() and (root / path).is_file():
            declared.append(path)
    for path in declared:
        collect(path, declared=True)
    return [(source, name) for name, source in sorted(files.items())]
