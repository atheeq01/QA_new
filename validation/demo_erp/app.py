"""Small customer screen for a real end-to-end demo. Add --buggy to plant the duplicate-phone defect."""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CUSTOMERS: list[dict] = []
BUGGY = "--buggy" in sys.argv

PAGE = """<!doctype html><meta charset="utf-8"><title>Customer List</title>
<style>body{font:16px system-ui;max-width:420px;margin:40px auto}input,button{font:inherit;padding:6px;margin:4px 0}</style>
<h1>Customers</h1>
<label>Name <input data-testid="NameTextBox" id="name"></label><br>
<label>Phone <input data-testid="PhoneTextBox" id="phone"></label><br>
<button data-testid="SaveButton" id="save">Save</button>
<button data-testid="CancelButton" id="cancel">Cancel</button>
<p data-testid="StatusText" id="status" role="status">Ready</p>
<ul data-testid="CustomerGrid" id="grid"></ul>
<script>
const $ = (id) => document.getElementById(id);
async function load() {
  const rows = await (await fetch("/api/customers")).json();
  $("grid").replaceChildren(...rows.map((c) => Object.assign(document.createElement("li"), {textContent: c.name + " " + c.phone})));
}
$("save").onclick = async () => {
  const name = $("name").value.trim(), phone = $("phone").value.trim();
  if (!name) return ($("status").textContent = "Name is required");
  if (!/^[0-9]+$/.test(phone)) return ($("status").textContent = "Invalid phone number");
  const res = await fetch("/api/customers", {method: "POST", body: JSON.stringify({name, phone})});
  await load();
  $("status").textContent = res.ok ? "Saved" : "Duplicate phone number";
};
$("cancel").onclick = () => { $("name").value = $("phone").value = ""; };
load();
</script>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: str, kind: str = "application/json") -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/api/customers":
            self._send(200, json.dumps(CUSTOMERS))
        elif self.path == "/":
            self._send(200, PAGE, "text/html")
        else:
            self._send(204, "")

    def do_POST(self) -> None:
        row = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not BUGGY and any(c["phone"] == row["phone"] for c in CUSTOMERS):
            self._send(409, '{"error": "duplicate phone"}')
            return
        CUSTOMERS.append(row)
        self._send(201, "{}")

    def log_message(self, *args) -> None:
        pass


if __name__ == "__main__":
    print(f"Demo ERP ({'buggy' if BUGGY else 'clean'}) on http://127.0.0.1:8770/")
    ThreadingHTTPServer(("127.0.0.1", 8770), Handler).serve_forever()
