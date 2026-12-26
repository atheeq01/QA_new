from pathlib import Path
from typing import Protocol


class Driver(Protocol):
    def explore(
        self,
        target: str,
        output: Path,
        *,
        runtime: str = "web",
        build_id: str | None = None,
    ) -> dict: ...
    def snapshot(self, output: Path) -> str: ...
    def act(
        self,
        action: str,
        target: str,
        output: Path,
        *,
        runtime: str = "web",
        build_id: str | None = None,
    ) -> dict: ...
    def run_tests(
        self,
        directory: Path,
        target: str,
        attempt: Path,
        *,
        metadata: dict | None = None,
    ) -> list[dict]: ...
