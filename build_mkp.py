#!/usr/bin/env python3
# Copyright (C) 2026 Michael Kranz <michasHL> - License: GNU General Public License v2
"""Build deterministic Checkmk Extension Packages (.mkp) from source trees.

Each package directory contains:
  - manifest.json          Package metadata (name, version, title, author, ...)
  - cmk_addons_plugins/    Files installed into local/lib/python3/cmk_addons/plugins/
  - agents/                Optional files installed into local/share/check_mk/agents/

The output .mkp is a gzipped tar archive matching cmk-mkp-tool's format:
  - info                   Python repr of the manifest dictionary
  - info.json              JSON serialization of the manifest dictionary
  - <part>.tar             Uncompressed tar archive for each non-empty package part
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import pathlib
import pprint
import sys
import tarfile
from typing import Any

PARTS = ("cmk_addons_plugins", "agents")
PACKAGED_BY = "cmk-mkp-tool 3.0.0"


def _collect_part_files(part_dir: pathlib.Path) -> list[str]:
    if not part_dir.is_dir():
        return []
    files: list[str] = []
    for path in sorted(part_dir.rglob("*")):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        files.append(path.relative_to(part_dir).as_posix())
    return files


def _build_subtar(part_dir: pathlib.Path, rel_files: list[str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for rel in rel_files:
            src = part_dir / rel
            data = src.read_bytes()
            info = tarfile.TarInfo(name=rel)
            info.size = len(data)
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mode = 0o755 if (src.stat().st_mode & 0o111) else 0o644
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _build_deterministic_tgz(entries: list[tuple[str, bytes]]) -> bytes:
    raw_tar = io.BytesIO()
    with tarfile.open(fileobj=raw_tar, mode="w") as tf:
        for name, data in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))

    gz_buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=gz_buf, mtime=0, compresslevel=9) as gz:
        gz.write(raw_tar.getvalue())
    return gz_buf.getvalue()


def build_package(pkg_dir: pathlib.Path, out_dir: pathlib.Path) -> tuple[pathlib.Path, str]:
    manifest_path = pkg_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing manifest.json in {pkg_dir}")

    meta: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    files_map: dict[str, list[str]] = {}
    subtars: list[tuple[str, bytes]] = []

    for part in PARTS:
        part_dir = pkg_dir / part
        rel_files = _collect_part_files(part_dir)
        if rel_files:
            files_map[part] = rel_files
            subtars.append((f"{part}.tar", _build_subtar(part_dir, rel_files)))

    manifest: dict[str, Any] = {
        "author": meta["author"],
        "description": meta["description"],
        "download_url": meta["download_url"],
        "files": files_map,
        "name": meta["name"],
        "title": meta["title"],
        "version": meta["version"],
        "version.min_required": meta.get("version.min_required", "2.4.0"),
        "version.packaged": PACKAGED_BY,
        "version.usable_until": meta.get("version.usable_until"),
    }

    info_py = (pprint.pformat(manifest, sort_dicts=True) + "\n").encode("utf-8")
    info_json = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")

    entries = [("info", info_py), ("info.json", info_json), *subtars]
    mkp_bytes = _build_deterministic_tgz(entries)

    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{manifest['name']}-{manifest['version']}.mkp"
    out_file.write_bytes(mkp_bytes)
    sha256 = hashlib.sha256(mkp_bytes).hexdigest()
    return out_file, sha256


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Checkmk .mkp packages")
    parser.add_argument(
        "--source-dir",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().parent,
        help="Directory containing MKP source subdirectories",
    )
    parser.add_argument(
        "--out-dir",
        type=pathlib.Path,
        required=True,
        help="Directory where built .mkp files are written",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON summary of built packages",
    )
    parser.add_argument(
        "packages",
        nargs="*",
        help="Specific package names to build (default: all subdirectories with manifest.json)",
    )
    args = parser.parse_args(argv)

    if args.packages:
        pkg_dirs = [args.source_dir / p for p in args.packages]
    else:
        pkg_dirs = sorted(p.parent for p in args.source_dir.glob("*/manifest.json"))

    if not pkg_dirs:
        print("No MKP packages found.", file=sys.stderr)
        return 1

    results: list[dict[str, str]] = []
    for pkg_dir in pkg_dirs:
        out_file, sha256 = build_package(pkg_dir, args.out_dir)
        meta = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
        results.append(
            {
                "name": meta["name"],
                "version": meta["version"],
                "path": str(out_file),
                "sha256": sha256,
            }
        )

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for item in results:
            print(f"{item['name']} {item['version']} -> {item['path']} ({item['sha256'][:12]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
