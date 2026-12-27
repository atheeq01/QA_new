"""Small customer screen for a real end-to-end demo.

Flags:
  --buggy        Plant the duplicate-phone defect (shows Saved and saves duplicate).
  --silent-save  Show the correct messages while still saving invalid, duplicate, and cancelled records.
  --save-delay   Seconds to sleep before saving a POST /api/customers record (default: 0).
  --port <int>   Port to bind on 127.0.0.1 (default: 8770).
"""

import argparse
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CUSTOMERS: list[dict] = []
BUGGY = "--buggy" in sys.argv
SILENT_SAVE = "--silent-save" in sys.argv

PAGE_TEMPLATE = """<!doctype html><meta charset="utf-8"><title>Customer List</title>
<style>body{font:16px system-ui;max-width:420px;margin:40px auto}input,button{font:inherit;padding:6px;margin:4px 0}</style>
<body data-op-state="idle" data-op-seq="0">
<h1>Customers</h1>
<label>Name <input data-testid="NameTextBox" id="name"></label><br>
<label>Phone <input data-testid="PhoneTextBox" id="phone"></label><br>
<button data-testid="SaveButton" id="save">Save</button>
<button data-testid="CancelButton" id="cancel">Cancel</button>
<p data-testid="StatusText" id="status" role="status">Ready</p>
<ul data-testid="CustomerGrid" id="grid" data-loaded="false"></ul>
<script>
const SILENT_SAVE = __SILENT_SAVE__;
const $ = (id) => document.getElementById(id);
async function runOp(fn) {
  document.body.dataset.opState = "busy";
  try {
    await fn();
  } finally {
    document.body.dataset.opSeq = String(Number(document.body.dataset.opSeq || "0") + 1);
    document.body.dataset.opState = "idle";
  }
}
async function load() {
  $("grid").dataset.loaded = "false";
  const rows = await (await fetch("/api/customers")).json();
  $("grid").replaceChildren(...rows.map((c) => Object.assign(document.createElement("li"), {textContent: c.name + " " + c.phone})));
  $("grid").dataset.loaded = "true";
}
$("save").onclick = () => runOp(async () => {
  const name = $("name").value.trim(), phone = $("phone").value.trim();
  if (!name) {
    if (SILENT_SAVE) {
      await fetch("/api/customers", {method: "POST", body: JSON.stringify({name, phone})});
      await load();
    }
    $("status").textContent = "Name is required";
    return;
  }
  if (!/^[0-9]+$/.test(phone)) {
    if (SILENT_SAVE) {
      await fetch("/api/customers", {method: "POST", body: JSON.stringify({name, phone})});
      await load();
    }
    $("status").textContent = "Invalid phone number";
    return;
  }
  const res = await fetch("/api/customers", {method: "POST", body: JSON.stringify({name, phone})});
  await load();
  $("status").textContent = res.ok ? "Saved" : "Duplicate phone number";
});
$("cancel").onclick = () => runOp(async () => {
  const name = $("name").value.trim(), phone = $("phone").value.trim();
  if (SILENT_SAVE && (name || phone)) {
    await fetch("/api/customers", {method: "POST", body: JSON.stringify({name, phone})});
    await load();
  }
  $("name").value = $("phone").value = "";
});
load();
</script></body>"""

PAGE = PAGE_TEMPLATE.replace("__SILENT_SAVE__", "true" if SILENT_SAVE else "false")


class DemoErpServer(ThreadingHTTPServer):
    def __init__(
        self,
        server_address,
        handler_cls,
        *,
        buggy: bool = False,
        silent_save: bool = False,
        save_delay: float = 0.0,
        customers: list[dict] | None = None,
    ):
        self.buggy = buggy
        self.silent_save = silent_save
        self.save_delay = save_delay
        self.customers = customers if customers is not None else []
        super().__init__(server_address, handler_cls)


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: str, kind: str = "application/json") -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _customers(self) -> list[dict]:
        return getattr(self.server, "customers", CUSTOMERS)

    def _buggy(self) -> bool:
        return getattr(self.server, "buggy", BUGGY)

    def _silent_save(self) -> bool:
        return getattr(self.server, "silent_save", SILENT_SAVE)

    def _save_delay(self) -> float:
        return float(getattr(self.server, "save_delay", 0.0))

    def do_GET(self) -> None:
        if self.path == "/api/customers":
            self._send(200, json.dumps(self._customers()))
        elif self.path == "/":
            page = PAGE_TEMPLATE.replace("__SILENT_SAVE__", "true" if self._silent_save() else "false")
            self._send(200, page, "text/html")
        else:
            self._send(204, "")

    def do_POST(self) -> None:
        row = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        delay = self._save_delay()
        if delay > 0:
            time.sleep(delay)
        customers = self._customers()
        is_duplicate = any(c["phone"] == row["phone"] for c in customers)
        if is_duplicate and self._silent_save():
            customers.append(row)
            self._send(409, '{"error": "duplicate phone"}')
            return
        if not self._buggy() and is_duplicate:
            self._send(409, '{"error": "duplicate phone"}')
            return
        customers.append(row)
        self._send(201, "{}")

    def log_message(self, *args) -> None:
        pass


def create_server(
    host: str = "127.0.0.1",
    port: int = 8770,
    *,
    buggy: bool = False,
    silent_save: bool = False,
    save_delay: float = 0.0,
) -> DemoErpServer:
    """Create a DemoErpServer instance with isolated customer storage."""
    return DemoErpServer(
        (host, port),
        Handler,
        buggy=buggy,
        silent_save=silent_save,
        save_delay=save_delay,
        customers=[],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the Demo ERP customer screen")
    parser.add_argument("--buggy", action="store_true")
    parser.add_argument("--silent-save", action="store_true")
    parser.add_argument("--save-delay", type=float, default=0.0)
    parser.add_argument("--port", type=int, default=8770)
    args = parser.parse_args()
    mode = "silent-save" if args.silent_save else ("buggy" if args.buggy else "clean")
    print(f"Demo ERP ({mode}) on http://127.0.0.1:{args.port}/")
    create_server(
        "127.0.0.1",
        args.port,
        buggy=args.buggy,
        silent_save=args.silent_save,
        save_delay=args.save_delay,
    ).serve_forever()
