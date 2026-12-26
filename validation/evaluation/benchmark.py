"""Isolated regression test of the QA system. No user session or external targets."""

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread
from uuid import uuid4
from wsgiref.simple_server import WSGIRequestHandler, make_server

from backend.app.main import ROOT, session
from backend.app.runner import run
from backend.app.schemas.intake import Request
from validation.demo_app.app import create_app
from validation.evaluation.summary import publish


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


@contextmanager
def server(variant):
    with make_server("127.0.0.1", 0, create_app(variant), handler_class=Quiet) as httpd:
        thread = Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_port}/"
        finally:
            httpd.shutdown()
            thread.join()


def benchmark():
    from shutil import copytree
    from tempfile import TemporaryDirectory

    with (
        TemporaryDirectory() as tmp,
        server("clean") as clean,
        server("buggy") as buggy,
    ):
        # Exercise the approval branch with a synthetic decision only in a
        # disposable integration test. Targets are bound to our own WSGI apps.
        home = Path(tmp)
        inputs = json.loads((ROOT / "config/demo.json").read_bytes())
        inputs.update(
            repo=ROOT / "validation/demo_app/public", target=clean, use_gemini=False
        )
        thread = str(uuid4())
        review = session(home, thread, Request(**inputs))
        if review["phase"] != "review" or review["gaps"]:
            raise ValueError(
                f"Expected complete case review, got {review['phase']} {review.get('reason')}"
            )
        pending = review["pending"]
        result = session(
            home,
            thread,
            response={
                "ticket": pending["ticket"],
                "action": "approve",
                "digest": pending["digest"],
            },
        )
        if result["phase"] != "complete":
            raise ValueError(
                f"Clean execution stopped: {result['phase']} {result.get('reason')}"
            )
        directory = Path(result["attempt"]).parent
        dest = (
            ROOT
            / "runs"
            / "benchmark"
            / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        )
        copytree(result["attempt"], dest / "clean")
        print(f"Evidence directory: {dest}", flush=True)
        run(
            directory,
            buggy,
            dest / "buggy",
            metadata={"requirements": list(inputs["criteria"])},
        )
        publish(dest)
        return dest


if __name__ == "__main__":
    benchmark()
