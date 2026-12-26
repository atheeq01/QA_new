from playwright.sync_api import sync_playwright

from backend.app.dashboard import build, history, impact


def test_offline_controls_and_escaping(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "client.ts").write_text("invoke('save');invoke(dynamic)", encoding="utf-8")
    runs = tmp_path / "runs"
    damaged = runs / "trial #1" / "attempt-1"
    (damaged / "approved").mkdir(parents=True)
    (damaged / "results.json").write_text("[]", encoding="utf-8")
    (damaged / "report.html").write_text("saved report", encoding="utf-8")
    page_path = build(runs, repo)
    assert history(runs)[0]["status"] == "Unverified"
    assert history(runs)[0]["href"] == "trial%20%231/attempt-1/report.html"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(page_path.as_uri())
        assert page.locator("tbody tr").count() == 1
        assert "Excluded" in page.locator("tbody").inner_text()
        page.get_by_text("Tauri source", exact=True).first.click()
        assert "No matching command or handler" in page.locator("tbody").inner_text()
        page.locator("select").select_option("uncertain")
        assert page.locator("tbody tr").count() == 1
        page.locator("input").fill("missing")
        assert "No matching" in page.locator("#table").inner_text()
        page.get_by_role("button", name="Git impact").click()
        assert "--base" in page.locator("#table").inner_text()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="Run history").click()
        page.get_by_role("link").click()
        assert page.locator("body").inner_text() == "saved report"
        assert not errors
        browser.close()


def test_safe_embedding_and_rename(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "backend.app.dashboard.history",
        lambda _: [{"path": "</script><script>bad()</script>"}],
    )
    output = build(tmp_path)
    text = output.read_text(encoding="utf-8")
    assert "<script>bad()" not in text
    assert r"\u003c/script>" in text
    files = [
        {"status": "R", "old_path": "old.rs", "path": "new.rs"},
        {"status": "M", "path": "unrelated"},
    ]
    mapped = impact(
        [{"kind": "command", "name": "save", "path": "old.rs"}],
        files,
        [
            {"id": "A", "expected_command": "save"},
            {"id": "B", "evidence": ["candidate:old.rs:2"]},
        ],
    )
    assert mapped[0]["cases"] == ["A", "B"]
    assert mapped[1]["cases"] == []
