"""Run project checks with the selected Python environment, from any directory."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    for command in (
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "backend",
            "frontend",
            "validation",
            "scripts",
        ],
        [sys.executable, "-m", "pytest", "-q"],
        ["node", "--test", "validation/tauri/mock-harness.test.mjs"],
    ):
        result = subprocess.run(command, cwd=ROOT, check=False)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
