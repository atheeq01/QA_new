from contextlib import contextmanager
from html.parser import HTMLParser
from threading import Thread
from wsgiref.simple_server import make_server

from backend.app.runner import generate, run, verify_evidence


@contextmanager
def serve(app):
    with make_server("127.0.0.1", 0, app) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


class ReportLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(dict(attrs)["href"])


def test_native_replay_and_evidence(tmp_path):
    outside_requests = []

    def outside(environ, respond):
        outside_requests.append(environ["PATH_INFO"])
        respond("200 OK", [("Content-Type", "text/plain")])
        return [b"Wrong origin"]

    def target(environ, respond):
        path = environ["PATH_INFO"]
        if path in ("/inside", "/outside"):
            location = "/landing" if path == "/inside" else f"{outside_origin}/blocked"
            respond("302 Found", [("Location", location)])
            return [b""]
        assert path in ("/", "/landing")
        respond("200 OK", [("Content-Type", "text/html; charset=utf-8")])
        return [
            b"""
          <label>Note <input value="initial"></label>
          <label for="mode">Mode</label>
          <select id="mode"><option value="a">A</option><option value="b">B</option></select>
          <button onclick="document.querySelector('#result').textContent =
            location.pathname + ':' + document.querySelector('input').value +
            document.querySelector('select').value">Save</button>
          <form action="/inside"><button>In scope redirect</button></form>
          <form action="/outside"><button>Out of scope redirect</button></form>
          <div role="status" hidden>Hidden text</div><div id="result" role="status"></div>
        """
        ]

    def case(case_id, steps, expected, **kwargs):
        return {
            "id": case_id,
            "requirement": "REQ-1",
            "priority": "high",
            "preconditions": [],
            "data": {},
            "evidence": ["screenshot", "log"],
            "steps": steps,
            "expected": expected,
            **kwargs,
        }

    def click(label):
        return {"action": "click", "label": label}

    edit = [
        {"action": "fill", "label": "Note", "value": ""},
        {"action": "select", "label": "Mode", "value": "b"},
        click("Save"),
    ]
    suite = [
        case("PASS", [click("In scope redirect"), *edit], "/landing:b"),
        case("FAIL", edit, "<wrong>"),
        case("SKIP", [], "ignored", skip_reason="Outside this journey"),
        case("BLOCK", [click("Out of scope redirect")], "ignored"),
    ]

    revision = tmp_path / "rev"
    attempt = tmp_path / "attempt"
    generate(suite, revision)
    with serve(outside) as outside_origin, serve(target) as approved:
        results = run(
            revision, approved, attempt, metadata={"requirements": ["REQ-MISSING"]}
        )

    assert [result["status"] for result in results] == [
        "passed",
        "failed",
        "skipped",
        "blocked",
    ], results
    assert results[0]["actual"] == "/landing:b"
    assert results[1]["assertion_mismatch"]
    assert results[1]["actual"] == "/:b"
    assert not outside_requests

    report = (attempt / "report.html").read_text(encoding="utf-8")
    assert "&lt;wrong&gt;" in report
    assert "REQ-MISSING" in report
    links = ReportLinks()
    links.feed(report)
    assert links.links
    assert all((attempt / link).is_file() for link in links.links)

    assert verify_evidence(attempt) == results
    (attempt / results[0]["screenshot"]).unlink()
    assert verify_evidence(attempt)[0]["status"] == "blocked"
