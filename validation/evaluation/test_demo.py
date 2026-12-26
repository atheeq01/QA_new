"""Independent black-box checks for the synthetic storefront variants."""

import json
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from validation.demo_app.app import create_app

SEED = json.loads((Path(__file__).parents[1] / "demo_app/public/seed.json").read_text())


class Status(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.text = ""

    def handle_starttag(self, tag, attrs):
        self.active = tag == "p" and dict(attrs).get("role") == "status"

    def handle_endtag(self, tag):
        if tag == "p":
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.text += data


def request(app, method="GET", path="/", data=None):
    env = {}
    setup_testing_defaults(env)
    env.update(REQUEST_METHOD=method, PATH_INFO=path)
    if method == "GET":
        env["QUERY_STRING"] = urlencode(data or {})
    else:
        body = urlencode(data or {}).encode()
        env.update(CONTENT_LENGTH=str(len(body)), **{"wsgi.input": BytesIO(body)})
    captured = {}
    response = b"".join(
        app(env, lambda status, headers: captured.update(status=status))
    )
    parser = Status()
    parser.feed(response.decode())
    assert captured["status"] == "200 OK"
    return parser.text


def test_independent_behavior_matrix_and_reset():
    account = SEED["account"]
    multi_query = "a"
    matches = [i["name"] for i in SEED["items"] if multi_query in i["name"].lower()]
    assert len(matches) > 1
    for variant in ("clean", "buggy"):
        app = create_app(variant)
        buggy = variant == "buggy"
        assert request(
            app, "POST", "/login", {"email": account["email"], "password": "wrong"}
        ) == ("Signed in" if buggy else "Email or password is incorrect.")
        assert (
            request(
                app,
                "POST",
                "/login",
                {"email": "nobody@example.test", "password": "wrong"},
            )
            == "Email or password is incorrect."
        )
        assert request(app, "POST", "/login", account) == "Signed in"
        assert (
            request(
                app,
                "POST",
                "/register",
                {
                    "name": "Maya",
                    "email": "maya2@example.test",
                    "password": "safe-pass",
                },
            )
            == "Registration complete"
        )
        assert request(
            app,
            "POST",
            "/register",
            {"name": "", "email": "maya2@example.test", "password": "safe-pass"},
        ) == (
            "Registration complete" if buggy else "Please complete all required fields."
        )
        item = SEED["items"][0]
        expected_total = item["price"] if buggy else item["price"] * 3
        assert (
            request(app, "POST", "/cart", {"item": item["id"], "qty": "3"})
            == f"{item['name']} × 3 — ${expected_total:.2f}"
        )
        assert (
            request(app, "POST", "/cart", {"item": item["id"], "qty": "1"})
            == f"{item['name']} × 1 — ${item['price']:.2f}"
        )
        expected = matches[:-1] if buggy else matches
        assert request(
            app, "GET", "/search", {"q": multi_query}
        ) == "Results: " + ", ".join(expected)
        assert (
            request(app, "GET", "/search", {"q": "nonexistent"})
            == "Results: No matches"
        )
        assert request(app, "GET", "/search", {"q": "ember"}) == "Results: Ember mug"
        # A fresh request has no persisted result from the preceding operation.
        assert request(app) == ""
