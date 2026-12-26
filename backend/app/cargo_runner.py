"""Review and run Rust function checks on a temporary copy of a trusted library."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import uuid4

import tomllib

from . import cargo_lock
from .runner import _report
from .rust_cases import render

ROOT = Path(__file__).resolve().parents[2]
LIMIT = 8 * 1024 * 1024


def _json(value):
    return (
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError("Expected a regular file up to 8 MiB")
    return path.read_bytes()


def _sources(root):
    source = root / "src"
    if source.is_symlink() or source.is_junction() or not source.is_dir():
        raise ValueError("Expected a src directory")
    files = {}
    size = 0
    for base, dirs, names in os.walk(source, onerror=_raise_io):
        for name in dirs:
            child = Path(base) / name
            if child.is_symlink() or child.is_junction():
                raise ValueError("Linked source directories are unsupported")
        for name in names:
            if not name.endswith(".rs"):
                continue
            path = Path(base) / name
            raw = _read(path)
            size += len(raw)
            if size > LIMIT or len(files) >= 256:
                raise ValueError("Source snapshot exceeds 256 files or 8 MiB")
            files[path.relative_to(root).as_posix()] = raw
    if "src/lib.rs" not in files:
        raise ValueError("Expected src/lib.rs")
    return files


def _raise_io(error):
    raise error


def _manifest(repo, *, generated=False):
    manifest = tomllib.loads(_read(repo / "Cargo.toml").decode())
    package = manifest.get("package", {})
    if not isinstance(package, dict) or not isinstance(manifest.get("lib", {}), dict):
        raise TypeError("Invalid Cargo package or library table")
    edition = package.get("edition")
    if edition not in ("2018", "2021", "2024"):
        raise ValueError("Specify Rust edition 2018, 2021 or 2024")
    if (
        ("workspace" in manifest and not generated)
        or any(
            manifest.get(key)
            for key in (
                "build-dependencies",
                "dev-dependencies",
                "features",
                "target",
                "workspace",
                "patch",
            )
        )
        or package.get("build")
        or (repo / "build.rs").exists()
        or manifest.get("lib", {}).get("path", "src/lib.rs") != "src/lib.rs"
        or manifest.get("lib", {}).get("proc-macro")
    ):
        raise ValueError(
            "Use a standalone library without build scripts, dev dependencies or custom features"
        )
    name, version = "qa_target", "0.0.0"
    extra, lib_name = "", ""
    if manifest.get("dependencies"):
        name, version = package.get("name", ""), package.get("version", "")
        if not cargo_lock.NAME.fullmatch(name) or not cargo_lock.VERSION.fullmatch(
            version
        ):
            raise ValueError(
                "A package name and version are required for locked builds"
            )
        extra = cargo_lock.declarations(manifest["dependencies"])
        lib_name = 'name = "qa_target"\n'
    if package.get("metadata", {}).get("qa", {}).get("runtime") == "tauri-mock-runtime":
        tauri = manifest.get("dependencies", {}).get("tauri")
        if not isinstance(tauri, dict) or "test" not in tauri.get("features", []):
            raise ValueError(
                "The Tauri MockRuntime label requires Tauri's test feature"
            )
        extra += '\n[package.metadata.qa]\nruntime = "tauri-mock-runtime"\n'
    return f"""[package]
name = "{name}"
version = "{version}"
edition = "{edition}"
build = false
autobins = false
autotests = false

[workspace]

[lib]
{lib_name}path = "src/lib.rs"

[[test]]
name = "reviewed"
path = "tests.rs"
{extra}""".encode()


def _lock(root, files):
    manifest = tomllib.loads(files["Cargo.toml"].decode())
    if manifest.get("dependencies"):
        package = manifest["package"]
        lock = _read(root / "Cargo.lock")
        cargo_lock.packages(lock, package["name"], package["version"])
        files["Cargo.lock"] = lock


def _review(files):
    contents = {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}
    return {"digest": hashlib.sha256(_json(contents)).hexdigest(), "files": contents}


def _write(directory, files):
    directory.mkdir(parents=True, exist_ok=False)
    for name, raw in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)


def prepare(repo: Path, cases_path: Path, review_dir: Path) -> dict:
    """Create a frozen, inspectable snapshot. No subprocess is launched."""
    repo = repo.resolve(strict=True)
    if review_dir.resolve().is_relative_to(repo):
        raise ValueError("Choose a review directory outside the target project")
    cases = json.loads(_read(cases_path))
    files = {
        "Cargo.toml": _manifest(repo),
        "cases.json": _json(cases),
        "tests.rs": render(cases).encode(),
        **_sources(repo),
    }
    _lock(repo, files)
    if any(len(raw) > LIMIT for raw in files.values()):
        raise ValueError("Generated review file exceeds 8 MiB")
    review = _review(files)
    _write(review_dir, {**files, "review.json": _json(review)})
    return review


def _approved(review_dir, digest):
    try:
        files = {
            name: _read(review_dir / name)
            for name in ("Cargo.toml", "cases.json", "tests.rs")
        }
        files.update(_sources(review_dir))
        _lock(review_dir, files)
        review = _review(files)
        if digest != review["digest"] or _read(review_dir / "review.json") != _json(
            review
        ):
            raise PermissionError("Review digest or snapshot changed")
        cases = json.loads(files["cases.json"])
        if (
            render(cases).encode() != files["tests.rs"]
            or _manifest(review_dir, generated=True) != files["Cargo.toml"]
        ):
            raise PermissionError("Generated Rust files changed")
        return files, cases
    except (ValueError, OSError, TypeError, AttributeError) as exc:
        raise PermissionError(
            "Review digest or snapshot changed. Prepare a new review."
        ) from exc


def _cargo(files):
    # A separate build tree and Cargo home isolate artifacts and user config.
    # Native code retains host permissions. Use only reviewed, trusted projects.
    with TemporaryDirectory(prefix="qa-cargo-") as tmp, TemporaryFile() as output:
        root = Path(tmp)
        work = root / "project"
        _write(work, {k: v for k, v in files.items() if k != "cases.json"})
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "PATH",
                "HOME",
                "USERPROFILE",
                "LOCALAPPDATA",
                "APPDATA",
                "SYSTEMROOT",
                "WINDIR",
                "RUSTUP_HOME",
                "TEMP",
                "TMP",
                "TMPDIR",
                "PATHEXT",
                "COMSPEC",
                "LIB",
                "INCLUDE",
                "LIBPATH",
                "PKG_CONFIG_PATH",
                "LIBRARY_PATH",
            }
        }
        env.update(
            CARGO_HOME=str(root / "cargo"),
            CARGO_NET_OFFLINE="true",
            CARGO_TERM_COLOR="never",
            CARGO_PROFILE_TEST_DEBUG="0",
            CARGO_BUILD_JOBS="6",
        )
        try:
            locked = "Cargo.lock" in files
            if locked:
                try:
                    cargo_lock.stage(files, root / "cargo")
                except ValueError as exc:
                    return None, (str(exc) + "\n").encode()
            proc = subprocess.run(
                [
                    "cargo",
                    "test",
                    "--offline",
                    *(["--locked"] if locked else []),
                    "--test",
                    "reviewed",
                    "--",
                    "--format",
                    "pretty",
                    "--test-threads=1",
                ],
                cwd=work,
                env=env,
                timeout=300 if locked else 120,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                check=False,
            )
            output.seek(0)
            return proc.returncode, output.read(LIMIT + 1)
        except subprocess.TimeoutExpired:
            return (
                None,
                b"Cargo exceeded the execution timeout. Inspect before retrying.\n",
            )
        except OSError:
            return None, b"Cargo could not start. Check the Rust toolchain.\n"


def _results(cases, code, log):
    text = log.decode("utf-8", errors="replace")
    matches = re.findall(
        r"^test (qa_[a-zA-Z0-9_]+) \.\.\. (ok|FAILED)\r?$", text, re.MULTILINE
    )
    names = {"qa_" + case["id"] for case in cases}
    outcomes = dict(matches)
    failed = sum(value == "FAILED" for value in outcomes.values())
    summary = f"test result: {'FAILED' if failed else 'ok'}. {len(cases) - failed} passed; {failed} failed; 0 ignored; 0 measured; 0 filtered out;"
    if (
        len(matches) != len(cases)
        or set(outcomes) != names
        or code != (101 if failed else 0)
        or not any(line.startswith(summary) for line in text.splitlines())
    ):
        outcomes = {}
    results = []
    for case in cases:
        name = "qa_" + case["id"]
        status = {"ok": "passed", "FAILED": "failed"}.get(outcomes.get(name), "blocked")
        results.append(
            {
                "id": case["id"],
                "test_id": name,
                "status": status,
                "log": "cargo.log",
                "details": {
                    "passed": "Rust assertion passed.",
                    "failed": "Test failed. Inspect the assertion or panic in the log.",
                    "blocked": "Build or test results incomplete. Inspect the Cargo log.",
                }[status],
                "finding": "",
                "screenshot": None,
                "observed": [],
            }
        )
    return results


def verify_cargo(attempt: Path):
    evidence = json.loads(_read(attempt / "cargo.json"))
    approved = attempt / "approved"
    _, cases = _approved(approved, evidence["digest"])
    log = _read(attempt / "cargo.log")
    if hashlib.sha256(log).hexdigest() != evidence["log_sha256"]:
        raise ValueError("Cargo evidence changed")
    return _results(cases, evidence["exit_code"], log)


def mock_runtime(manifest: bytes) -> bool:
    package = tomllib.loads(manifest.decode())["package"]
    return (
        package.get("metadata", {}).get("qa", {}).get("runtime") == "tauri-mock-runtime"
    )


def execute(review_dir: Path, digest: str) -> dict:
    files, cases = _approved(review_dir, digest)
    attempt = review_dir / "attempt-1"
    attempt.mkdir(exist_ok=False)
    _write(attempt / "approved", {**files, "review.json": _json(_review(files))})
    code, log = _cargo(files)
    if len(log) > LIMIT:
        code, log = None, b"Cargo log exceeded 8 MiB. Results unavailable.\n"
    (attempt / "cargo.log").write_bytes(log)
    evidence = {
        "digest": digest,
        "exit_code": code,
        "log_sha256": hashlib.sha256(log).hexdigest(),
    }
    (attempt / "cargo.json").write_bytes(_json(evidence))
    results = verify_cargo(attempt)
    (attempt / "results.json").write_bytes(_json(results))
    suite = [
        {
            **case,
            "requirement": case["command"],
            "expected": json.dumps(case["expected"], ensure_ascii=False),
        }
        for case in cases
    ]
    _report(
        attempt,
        suite,
        results,
        "Rust library · " + digest[:12],
        {"runtime": "cargo", "mock_runtime": mock_runtime(files["Cargo.toml"])},
    )
    return {"attempt": str(attempt), "results": results}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    plan = commands.add_parser("prepare")
    plan.add_argument("repo", type=Path)
    plan.add_argument("cases", type=Path)
    run = commands.add_parser(
        "execute", help="Run trusted native code with host permissions"
    )
    run.add_argument("review", type=Path)
    run.add_argument("--digest", required=True)
    args = cli.parse_args()
    try:
        if args.action == "prepare":
            directory = ROOT / "runs" / "cargo" / str(uuid4())
            review = prepare(args.repo, args.cases, directory)
            print(
                json.dumps(
                    {
                        "review": str(directory),
                        "digest": review["digest"],
                        "notice": "Inspect the copied source and tests.rs. Execution runs native code with host permissions.",
                    },
                    indent=2,
                )
            )
            return 0
        result = execute(args.review, args.digest)
        print(json.dumps(result, indent=2))
        return int(any(row["status"] != "passed" for row in result["results"]))
    except (ValueError, TypeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
