"""Validate registry-only library dependencies and stage pinned local crates."""

import hashlib
import json
import os
import re
from pathlib import Path

import tomllib

REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
CACHE = "index.crates.io-1949cf8c6b5b557f"
NAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_-]{0,99}")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.+-]+)?")


def declarations(deps):
    if not isinstance(deps, dict):
        raise TypeError("Invalid dependencies table")
    lines = ["", "[dependencies]"]
    for name, spec in sorted(deps.items()):
        if isinstance(spec, str):
            spec = {"version": spec}
        if (
            not NAME.fullmatch(name)
            or not isinstance(spec, dict)
            or set(spec) - {"version", "features", "default-features"}
            or not isinstance(spec.get("version"), str)
            or not spec["version"].strip()
            or type(spec.get("default-features", True)) is not bool
            or not isinstance(spec.get("features", []), list)
            or not all(isinstance(f, str) for f in spec.get("features", []))
        ):
            raise ValueError(
                "Only versioned crates.io dependencies with optional features are supported"
            )
        fields = ", ".join(f"{k} = {json.dumps(v)}" for k, v in sorted(spec.items()))
        lines.append(f'"{name}" = {{ {fields} }}')
    return "\n".join(lines) + "\n"


def packages(lock, name, version):
    rows = tomllib.loads(lock.decode("utf-8")).get("package", [])
    if not isinstance(rows, list) or not 2 <= len(rows) <= 2048:
        raise ValueError("Expected a locked package and registry dependencies")
    roots = []
    crates = []
    for row in rows:
        if (
            not isinstance(row, dict)
            or not NAME.fullmatch(row.get("name", ""))
            or not VERSION.fullmatch(row.get("version", ""))
        ):
            raise ValueError("Invalid locked crate")
        if "source" not in row:
            roots.append((row["name"], row["version"]))
        elif row["source"] == REGISTRY and re.fullmatch(
            "[a-f0-9]{64}", row.get("checksum", "")
        ):
            crates.append(row)
        else:
            raise ValueError("Only checksummed crates.io packages are supported")
    if roots != [(name, version)]:
        raise ValueError("Cargo.lock must contain one matching root package")
    return crates


def _index_path(name):
    name = name.lower()
    if len(name) < 3:
        return Path(str(len(name)), name)
    if len(name) == 3:
        return Path("3", name[0], name)
    return Path(name[:2], name[2:4], name)


def stage(files, home):
    """Copy sparse metadata and verified archives only. Never reuse Cargo config."""
    package = tomllib.loads(files["Cargo.toml"].decode())["package"]
    crates = packages(files["Cargo.lock"], package["name"], package["version"])
    registry = Path(os.environ.get("CARGO_HOME") or Path.home() / ".cargo") / "registry"
    index = Path("index") / CACHE
    dest = home / "registry"
    (dest / index).mkdir(parents=True)
    (dest / index / "config.json").write_text(
        '{"dl":"https://static.crates.io/crates"}', encoding="utf-8"
    )
    for row in crates:
        name, version = row["name"], row["version"]
        metadata = index / ".cache" / _index_path(name)
        archive = Path("cache") / CACHE / f"{name}-{version}.crate"
        for path in (metadata, archive):
            source = registry / path
            # Locks include crates for other targets. Cargo offline enforces
            # availability of archives required by the selected platform.
            if path == archive and not source.exists():
                continue
            if source.is_symlink() or not source.is_file():
                raise ValueError(f"Missing offline cache entry for {name} {version}")
            raw = source.read_bytes()
            if path == archive and hashlib.sha256(raw).hexdigest() != row["checksum"]:
                raise ValueError(f"Checksum mismatch for {name} {version}")
            (dest / path).parent.mkdir(parents=True, exist_ok=True)
            (dest / path).write_bytes(raw)
