"""Read-only Playwright MCP discovery for an explicitly supplied web target."""

import asyncio
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .._ipc import MOCK_VERSION

CLI = Path(__file__).resolve().parents[3] / "node_modules/@playwright/mcp/cli.js"


async def _require_mock(session, build_id=None):
    # Evaluate only a fixed readiness predicate. Never evaluate page-supplied text.
    predicate = f"""() => {{
        const state = window.__QA_TAURI__;
        const build = {json.dumps(build_id)};
        return state?.version === '{MOCK_VERSION}' && state.blocked === false
            && Array.isArray(state.calls) && (build === null || state.buildId === build);
    }}"""
    result = await session.call_tool("browser_evaluate", {"function": predicate})
    text = getattr(result.content[0], "text", "") if result.content else ""
    if result.isError or text.splitlines()[:2] != ["### Result", "true"]:
        raise RuntimeError("Tauri mock harness unavailable or blocked")


async def _discover(
    target: str, output: Path, *, runtime: str = "web", build_id: str | None = None
) -> dict:
    if runtime not in ("web", "tauri-mock"):
        raise ValueError("Unknown discovery runtime")
    parsed = urlsplit(target)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("target must be an HTTP(S) URL")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    params = StdioServerParameters(
        command="node",
        args=[
            str(CLI),
            "--headless",
            "--browser",
            "chrome",
            "--isolated",
            "--allowed-origins",
            origin,
            "--timeout-navigation",
            "10000",
            "--timeout-action",
            "5000",
        ],
    )
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        navigation = await session.call_tool("browser_navigate", {"url": target})
        if navigation.isError:
            raise RuntimeError("MCP navigation failed")
        result = await session.call_tool("browser_snapshot", {})
        if result.isError:
            raise RuntimeError("MCP snapshot failed")
        if runtime == "tauri-mock":
            await _require_mock(session, build_id)
        snapshot = "\n".join(
            block.text for block in result.content if getattr(block, "text", None)
        )
    output.mkdir(parents=True, exist_ok=True)
    (output / "snapshot.txt").write_text(snapshot, encoding="utf-8")
    names = re.findall(
        r'^\s*- (textbox|spinbutton|searchbox|combobox|button) "([^"]+)"(?: \[|$)',
        snapshot,
        re.MULTILINE,
    )
    return {
        "labels": [label for role, label in names if role != "button"],
        "selects": [label for role, label in names if role == "combobox"],
        "buttons": [label for role, label in names if role == "button"],
        "snapshot": snapshot,
    }


def explore(
    target: str, output: Path, *, runtime: str = "web", build_id: str | None = None
) -> dict:
    """Navigate once and return accessible input/button names and snapshot."""
    return asyncio.run(
        asyncio.wait_for(
            _discover(target, Path(output), runtime=runtime, build_id=build_id),
            timeout=30,
        )
    )


def snapshot(output: Path) -> str:
    return (output / "snapshot.txt").read_text(encoding="utf-8")


def act(
    action: str,
    target: str,
    output: Path,
    *,
    runtime: str = "web",
    build_id: str | None = None,
) -> dict:
    if action != "inspect":
        raise PermissionError(
            "Discovery is read-only. Submit actions through reviewed tests."
        )
    return explore(target, output, runtime=runtime, build_id=build_id)


def run_tests(
    directory: Path, target: str, attempt: Path, *, metadata=None
) -> list[dict]:
    from ..runner import run

    return run(directory, target, attempt, metadata=metadata)
