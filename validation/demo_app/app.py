"""Small deterministic WSGI storefront demo. Run: python app.py clean|buggy."""

import html
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs
from wsgiref.simple_server import make_server

BASE_DIR = Path(__file__).resolve().parent
with (BASE_DIR / "public" / "seed.json").open(encoding="utf-8") as seed_file:
    SEED = json.load(seed_file)

STYLE = """
body{margin:0;background:#f4f7f5;color:#172821;font:16px system-ui}
header{background:#173f35;color:white;padding:22px max(calc((100vw - 960px)/2),24px)}
main{max-width:960px;margin:32px auto;padding:0 20px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:16px}
.card,section{background:white;border:1px solid #dce7e1;border-radius:14px;padding:20px;margin:14px 0}
input,button{font:inherit;padding:10px;border:1px solid #9aafa5;border-radius:8px}
button{background:#246d57;color:white;cursor:pointer}
.msg{padding:12px;background:#e4f2eb;border-radius:8px}
label{display:block;margin:8px 0}
"""


def create_app(variant="clean"):
    if variant not in ("clean", "buggy"):
        raise ValueError("variant must be clean or buggy")
    buggy = variant == "buggy"

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "/")
        form = parse_qs(environ.get("QUERY_STRING", ""))
        if method == "POST":
            raw = environ["wsgi.input"].read(int(environ.get("CONTENT_LENGTH") or 0))
            form = parse_qs(raw.decode())

        def val(key, default=""):
            return html.escape(form.get(key, [default])[0])

        msg = ""
        if method == "POST" and path == "/login":
            account = SEED["account"]
            credentials_match = (
                val("email") == account["email"]
                and val("password") == account["password"]
            )
            known_account = val("email") == account["email"]
            msg = (
                "Signed in"
                if known_account and (buggy or credentials_match)
                else "Email or password is incorrect."
            )
        elif method == "POST" and path == "/register":
            complete = all(val(key).strip() for key in ("name", "email", "password"))
            msg = (
                "Registration complete"
                if buggy or complete
                else "Please complete all required fields."
            )
        elif method == "POST" and path == "/cart":
            item = next(
                (entry for entry in SEED["items"] if entry["id"] == val("item")), None
            )
            try:
                qty = int(val("qty", "1"))
            except ValueError:
                qty = 1
            if item is None or not 1 <= qty <= 99:
                msg = "Please choose an item and quantity from 1 to 99."
            else:
                total = item["price"] * (1 if buggy else qty)
                msg = f"{item['name']} × {qty} — ${total:.2f}"
        elif method == "GET" and path == "/search" and val("q"):
            query = val("q").lower()
            items = [entry for entry in SEED["items"] if query in entry["name"].lower()]
            if buggy and len(items) > 1:
                items = items[:-1]
            names = (
                ", ".join(entry["name"] for entry in items) if items else "No matches"
            )
            msg = "Results: " + names

        status_message = f'<p class="msg" role="status">{msg}</p>' if msg else ""
        cards = "".join(
            f'''<article class="card"><h2>{html.escape(item["name"])}</h2>
            <p>${item["price"]:.2f}</p><form method="post" action="/cart">
            <input type="hidden" name="item" value="{item["id"]}">
            <label>Quantity for {html.escape(item["name"])}
            <input name="qty" type="number" min="1" max="99" value="1"></label>
            <button>Add {html.escape(item["name"])} to cart</button></form></article>'''
            for item in SEED["items"]
        )
        body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width"><title>Orchard Supply</title>
        <style>{STYLE}</style></head><body><header><strong>Orchard Supply</strong>
        <span>Thoughtful goods for everyday</span></header><main>
        <h1>Good things, simply found.</h1>
        <p>Browse the small collection or try the account and cart tools.</p>
        {status_message}<div class="grid">{cards}</div>
        <section><h2>Search the collection</h2><form action="/search">
        <label>Search the collection <input name="q"></label>
        <button>Search collection</button></form></section><div class="grid">
        <section><h2>Sign in</h2><form method="post" action="/login">
        <label>Sign-in email <input type="email" name="email"></label>
        <label>Sign-in password <input type="password" name="password"></label>
        <button>Sign in</button></form></section><section><h2>Create account</h2>
        <form method="post" action="/register"><label>Registration name <input name="name"></label>
        <label>Registration email <input type="email" name="email"></label>
        <label>Registration password <input type="password" name="password"></label>
        <button>Create account</button></form></section></div></main></body></html>""".encode()
        start_response(
            "200 OK",
            [
                ("Content-Type", "text/html; charset=utf-8"),
                ("Content-Length", str(len(body))),
            ],
        )
        return [body]

    return app


if __name__ == "__main__":
    selected_variant = sys.argv[1] if len(sys.argv) > 1 else "clean"
    with make_server("127.0.0.1", 8765, create_app(selected_variant)) as server:
        print("Serving at http://127.0.0.1:8765")
        server.serve_forever()
