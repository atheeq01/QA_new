"""Check a screen, run approved cases, list Git changes. No MCP.
Targets: http://...  (web) | cdp:http://127.0.0.1:9222  (Tauri) | window:Title  (WPF)"""
import os, re, subprocess, tempfile, time
from pathlib import Path

EVIDENCE = Path(__file__).parent / "evidence"

class Web:
    def __init__(self, target, log):
        from playwright.sync_api import sync_playwright
        self.pw, self.own = sync_playwright().start(), not target.startswith("cdp:")
        try:
            if self.own:
                if not re.match(r"https?://", target):
                    raise ValueError("Target must start with http://, https://, cdp: or window:")
                self.browser = self.pw.chromium.launch(channel=os.getenv("BROWSER_CHANNEL", "chrome"), headless=bool(os.getenv("HEADLESS")))
                self.page = self.browser.new_page()
            else:
                self.browser = self.pw.chromium.connect_over_cdp(target[4:])
                self.page = self.browser.contexts[0].pages[0]
            self.page.set_default_timeout(5000)
            short = lambda url: url.split("?")[0]  # query strings may hold tokens
            self.page.on("response", lambda r: r.status >= 400 and log.append(f"API {r.request.method} {short(r.url)} -> {r.status}"))
            self.page.on("requestfailed", lambda r: log.append(f"API {r.method} {short(r.url)} failed: {r.failure}"))
            self.page.on("pageerror", lambda e: log.append(f"PAGE ERROR {e}"))
            self.page.on("console", lambda m: m.type == "error" and log.append(f"CONSOLE {m.text}"))
            if self.own:
                self.page.goto(target)
        except Exception:
            self.close()
            raise
    def controls(self):
        return self.page.eval_on_selector_all("input,select,textarea,button,a[href],[role=button]", """els => els.map(e => ({
          target: e.id ? '#' + CSS.escape(e.id) : e.name ? `[name="${e.name}"]` : 'text=' + e.innerText.trim(),
          type: e.type || e.tagName.toLowerCase(), name: (e.labels?.[0]?.innerText || e.innerText || e.placeholder || '').trim(),
          enabled: !e.disabled}))""")
    def act(self, action, target, value):
        item = self.page.locator(target)
        if action == "click": item.click()
        elif action == "fill": item.fill(value)
        elif action == "select": item.select_option(value)
        else: raise ValueError(f"Unknown action {action}")
    def read(self, target):
        item = self.page.locator(target)
        item.wait_for(state="attached")
        if not item.is_visible(): return ""  # hidden text must not pass a check
        return item.evaluate("e => 'value' in e && e.value ? String(e.value) : e.innerText")
    def shot(self, path): self.page.screenshot(path=path, full_page=True)
    def close(self):
        if self.own and hasattr(self, "browser"): self.browser.close()
        self.pw.stop()

class Wpf:
    def __init__(self, target, log):
        from pywinauto import Desktop  # Windows only
        self.win = Desktop(backend="uia").window(title_re=".*" + re.escape(target[7:]) + ".*")
        self.win.wait("exists visible", 10)
    def find(self, target):
        item = self.win.child_window(auto_id=target)
        item.wait("exists visible", 5)
        return item.wrapper_object()
    def controls(self):
        return [{"target": c.element_info.automation_id, "type": c.element_info.control_type, "name": c.window_text(), "enabled": c.is_enabled()}
                for c in self.win.descendants() if c.element_info.automation_id]
    def act(self, action, target, value):
        item = self.find(target)
        if action == "click": item.click_input()
        elif action == "fill": item.set_edit_text(value)
        elif action == "select": item.select(value)
        else: raise ValueError(f"Unknown action {action}")
    def read(self, target):
        item = self.find(target)
        texts = [item.window_text()] + [c.window_text() for c in item.descendants()]
        if hasattr(item, "get_value"): texts.append(item.get_value())
        return " ".join(texts)
    def shot(self, path): self.win.capture_as_image().save(path)
    def close(self): pass

def connect(target, log):
    return (Wpf if target.startswith("window:") else Web)(target, log)

def scan(target):
    app = connect(target, [])
    try: return app.controls()
    finally: app.close()

def run(target, case):
    log, app, shot = [], None, ""
    note = lambda text: log.append(time.strftime("%H:%M:%S ") + text)
    try:
        steps, checks = case.get("steps") or [], case.get("checks") or []
        if not checks or not all(c.get("contains") for c in checks):
            raise ValueError("Every case needs a check with the expected text in 'contains'")
        app = connect(target, log)
        for s in steps:
            note(f"{s['action']} {s['target']}")
            app.act(s["action"], s["target"], str(s.get("value", "")))
        wrong = []
        for c in checks:
            end = time.time() + 5
            while c["contains"] not in (seen := app.read(c["target"])) and time.time() < end: time.sleep(0.2)
            if c["contains"] not in seen:
                wrong.append(f"{c['target']}: expected '{c['contains']}', saw '{seen[:200]}'")
        status, message = ("FAIL", "; ".join(wrong)) if wrong else ("PASS", "All checks matched")
    except Exception as e:
        status, message = "BLOCKED", f"The test could not finish: {str(e).splitlines()[0] if str(e) else type(e).__name__}"
    finally:
        if app:
            try:
                EVIDENCE.mkdir(exist_ok=True)
                shot = f"{time.time_ns()}.png"
                app.shot(str(EVIDENCE / shot))
            except Exception as e:
                shot = ""; note(f"No screenshot: {e}")
            app.close()
    return {"status": status, "message": message, "log": log, "screenshot": shot}

def changes(repo, base):
    """Places changed since a revision, named from Git's hunk headers."""
    if not re.fullmatch(r"\w[\w./~^-]*", base): raise ValueError("Bad revision")
    with tempfile.TemporaryDirectory() as tmp:
        attrs = Path(tmp, "attributes"); attrs.write_text("*.cs diff=csharp\n*.rs diff=rust\n")
        out = subprocess.run(["git", "-C", repo, "-c", f"core.attributesFile={attrs}", "diff", "--no-ext-diff", "--no-textconv", "-U0", base, "--"],
                             capture_output=True, text=True, errors="replace", timeout=60)
    if out.returncode: raise ValueError(out.stderr.strip()[:200])
    found, file = {}, ""
    for line in out.stdout.splitlines():
        if line.startswith("+++ "): file = line[6:]
        elif line.startswith("@@"): found[f"{file}: {line.split('@@', 2)[2].strip() or '(top of file)'}"] = 1
    return "\n".join(list(found)[:100])
