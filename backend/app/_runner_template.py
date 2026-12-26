"""Standalone Playwright pytest runtime copied into each approved test artifact."""

import hashlib
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from socketserver import BaseRequestHandler, TCPServer
from threading import Thread
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Error, expect, sync_playwright

# IPC_HELPERS
CASES = ()  # Replaced by the restricted renderer.
TIMEOUT = 4000


def origin(url):
    parsed = urlsplit(url)
    scheme = {"ws": "http", "wss": "https"}.get(parsed.scheme, parsed.scheme)
    port = parsed.port or {"http": 80, "https": 443}.get(scheme)
    return scheme, parsed.hostname, port


class RejectProxyRequest(BaseRequestHandler):
    def handle(self):
        self.request.close()


@contextmanager
def rejection_proxy():
    # Chrome follows redirects beyond Playwright's initial route handler.
    # Route every origin except the approved one through this local sink.
    with TCPServer(("127.0.0.1", 0), RejectProxyRequest) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}"
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def launch_browser(target):
    scheme, host, port = origin(target)
    host = f"[{host}]" if ":" in host else host
    with rejection_proxy() as proxy, sync_playwright() as playwright:
        options = {
            "headless": True,
            "timeout": 15_000,
            "proxy": {
                "server": proxy,
                "bypass": f"<-loopback>,{scheme}://{host}:{port}",
            },
            "args": [
                "--disable-quic",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            ],
        }
        try:
            browser = playwright.chromium.launch(**options)
        except Error as exc:
            if "Executable doesn't exist" not in str(exc):
                raise
            browser = playwright.chromium.launch(channel="chrome", **options)
        try:
            yield browser
        finally:
            browser.close()


def navigate(case, page, target, record):
    response = page.goto(target, wait_until="domcontentloaded", timeout=TIMEOUT)
    if response is None or response.status >= 400:
        raise RuntimeError("Target did not return a usable page")
    # IPC_START
    for index, step in enumerate(case["steps"], start=1):
        action, label = step["action"], step["label"]
        record["activity"].append(f"Step {index}: {action} {label}")
        if action == "click":
            # IPC_CLICK
            page.get_by_role("button", name=label, exact=True).click()
            # IPC_AFTER_CLICK
        elif action == "fill":
            page.get_by_label(label, exact=True).fill(step["value"])
        elif action == "select":
            page.get_by_label(label, exact=True).select_option(value=step["value"])

    record["activity"].append("Checking the approved exact visible result")
    # Filter for visibility before asserting the exact text.
    visible = page.get_by_role(case.get("result_role", "status")).filter(visible=True)
    expected = case["expected"]
    try:
        exact = re.compile(r"^" + re.escape(expected) + r"(?![\s\S])")
        expect(visible).to_have_text(exact, use_inner_text=True, timeout=TIMEOUT)
    except AssertionError:
        record["observed"] = [text[:240] for text in visible.all_inner_texts()[:4]]
        record.update(
            status="failed", details="Assertion did not match the observed result."
        )
    else:
        record["assertion_passed"] = True
        record.update(
            status="passed", details="Observed the exact approved visible result."
        )
    texts = visible.all_inner_texts()
    record["actual"] = texts[0] if len(texts) == 1 else None
    # IPC_END


def execute(case, browser, target, record, artifact):
    context = browser.new_context(service_workers="block", accept_downloads=False)
    allowed = origin(target)
    denied, bad_navigation = [], []
    page = None

    def request(route):
        if origin(route.request.url) == allowed:
            route.continue_()
        else:
            route.abort()

    def observe_request(request):
        if origin(request.url) != allowed:
            denied.append(origin(request.url))

    def observe_response(response):
        request = response.request
        if request.is_navigation_request() and response.status >= 400:
            bad_navigation.append(response.status)

    def websocket(route):
        if origin(route.url) == allowed:
            route.connect_to_server()
        else:
            denied.append(origin(route.url))
            route.close()

    try:
        context.route(re.compile(r"^https?://"), request)
        context.route_web_socket(re.compile(r"^wss?://"), websocket)
        context.on("request", observe_request)
        context.on("response", observe_response)
        page = context.new_page()
        page.set_default_timeout(TIMEOUT)
        navigate(case, page, target, record)
        # IPC_BLOCKED
    except (Error, RuntimeError) as exc:
        record.update(
            status="blocked",
            details=f"Browser action could not complete ({type(exc).__name__}).",
        )
    finally:
        if denied:
            record.update(
                status="blocked", details="An out-of-scope browser request was denied."
            )
        elif bad_navigation:
            record.update(
                status="blocked",
                details=f"Target navigation returned HTTP {bad_navigation[-1]}.",
            )
        if page is not None:
            try:
                screenshot = page.screenshot(
                    path=artifact.with_suffix(".png"),
                    timeout=TIMEOUT,
                    animations="disabled",
                    mask=[page.locator("input[type=password]")],
                )
                record["screenshot_sha256"] = hashlib.sha256(screenshot).hexdigest()
            except Error:
                record["activity"].append("Screenshot capture did not complete")
        context.close()


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_approved_case(case):
    attempt = Path(os.environ.get("QA_ATTEMPT", "test-evidence")).resolve()
    target = os.environ.get("QA_TARGET", "")
    artifact = attempt / "evidence" / f"case-{case['id']}"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "id": case["id"],
        "status": "blocked",
        "details": "Execution did not complete.",
        "activity": [],
        "assertion_passed": False,
    }
    try:
        if case.get("skip_reason"):
            record.update(status="skipped", details=case["skip_reason"])
        elif case.get("blocked_reason"):
            record.update(status="blocked", details=case["blocked_reason"])
        elif origin(target)[0] not in ("http", "https") or not origin(target)[1]:
            record.update(details="Set QA_TARGET to the approved HTTP(S) target.")
        else:
            try:
                with launch_browser(target) as browser:
                    execute(case, browser, target, record, artifact)
            except (Error, OSError, RuntimeError) as exc:
                record.update(
                    status="blocked",
                    details=f"Browser execution failed ({type(exc).__name__}).",
                )
    finally:
        artifact.with_suffix(".json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    if record["status"] == "skipped":
        pytest.skip(record["details"])
    if record["status"] != "passed":
        pytest.fail(record["details"], pytrace=False)
