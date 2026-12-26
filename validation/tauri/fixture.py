"""Synthetic browser journey whose UI masks IPC failures for regression tests."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from wsgiref.simple_server import make_server

HERE = Path(__file__).resolve().parent
API = HERE.parents[1] / "node_modules/@tauri-apps/api"
MODULES = {
    "/mock-harness.mjs": HERE / "mock-harness.mjs",
    "/core.js": API / "core.js",
    "/mocks.js": API / "mocks.js",
    "/external/tslib/tslib.es6.js": API / "external/tslib/tslib.es6.js",
}
PAGE = b"""<!doctype html>
<title>Synthetic Tauri journey</title>
<label>Name <input value="Maya"></label>
<button>Greet</button>
<button>Unknown</button>
<button>Mismatch</button>
<button>No call</button>
<button>Other</button>
<button>Replace</button>
<div role="status"></div>
<script type="importmap">
{"imports":{"@tauri-apps/api/mocks":"/mocks.js","@tauri-apps/api/core":"/core.js"}}
</script>
<script type="module">
import { invoke } from '@tauri-apps/api/core';
import { installJourney } from '/mock-harness.mjs';
const greeting = { payload: { name: 'Maya' }, result: 'Hello Maya' };
const fixtures = { greet: greeting, other: greeting };
const buildId = location.pathname === '/different' ? 'demo-v2' : 'demo-v1';
if (location.pathname !== '/missing') {
  installJourney(fixtures, { buildId });
  // A startup greeting must never satisfy the later button's IPC requirement.
  await invoke('greet', { name: 'Maya' });
}
for (const button of document.querySelectorAll('button')) {
  button.onclick = async () => {
    const action = button.textContent;
    let result = 'Hello Maya';
    if (action === 'Replace') {
      await invoke('unapproved').catch(() => {});
      installJourney(fixtures, { buildId });
    }
    if (action !== 'No call') {
      const command = { Unknown: 'unapproved', Other: 'other' }[action] ?? 'greet';
      const name = action === 'Mismatch' ? 'Other' : document.querySelector('input').value;
      try {
        result = await invoke(command, { name });
      } catch {
        // Deliberately display success to exercise the runner's independent IPC checks.
      }
    }
    document.querySelector('[role=status]').textContent = result;
  };
}
</script>"""


def _app(environ, respond):
    path = environ["PATH_INFO"]
    if path in ("/", "/missing", "/different"):
        respond("200 OK", [("Content-Type", "text/html; charset=utf-8")])
        return [PAGE]
    if path in MODULES:
        respond("200 OK", [("Content-Type", "text/javascript")])
        return [MODULES[path].read_bytes()]
    respond("404 Not Found", [("Content-Type", "text/plain")])
    return [b"Not found"]


@contextmanager
def serve_journey() -> Iterator[str]:
    """Serve only the journey and its pinned local modules on loopback."""
    with make_server("127.0.0.1", 0, _app) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()
