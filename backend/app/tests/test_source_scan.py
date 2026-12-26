import pytest

from backend.app.source_scan import scan


def test_tauri_inventory(tmp_path):
    rust = tmp_path / "src-tauri"
    (rust / "capabilities").mkdir(parents=True)
    (rust / "capabilities/default.json").write_text("{}")
    (rust / "tauri.conf.json").write_text("{}")
    (rust / "lib.rs").write_text(
        """// #[tauri::command] fn not_real() {}
use tauri::command as action;
#[tauri::command(rename_all = "snake_case")]
pub async fn greet() {}
#[action] fn save() {}
let _ = r#"tauri::generate_handler![fake]"#;
tauri::generate_handler![commands::greet,
 save,];
"""
    )
    (tmp_path / "main.ts").write_text(
        """import {invoke as run} from "@tauri-apps/api/core";
/* invoke('false')
emit('false') */
const text = "invoke('ignored')";
run<Array<string>>('greet', { secret: "private" });
window.__TAURI__.core.invoke('save');
listen('user:ready', onReady);
emit("refresh");
emitTo("main", "update", {});
invoke(variable);
invoke('prefix' + variable);
listen(`event-${id}`, fn);
"""
    )
    rows = scan(tmp_path)
    assert all(set(row) == {"kind", "name", "path", "line"} for row in rows)
    assert [(r["kind"], r["name"], r["line"]) for r in rows] == [
        ("invoke", "greet", 5),
        ("invoke", "save", 6),
        ("listen", "user:ready", 7),
        ("emit", "refresh", 8),
        ("emit", "update", 9),
        ("uncertain", "invoke", 10),
        ("uncertain", "invoke", 11),
        ("uncertain", "listen", 12),
        ("capability", "default.json", 1),
        ("command", "greet", 4),
        ("command", "save", 5),
        ("handler", "greet", 7),
        ("handler", "save", 8),
        ("config", "tauri.conf.json", 1),
    ]
    assert rows[8]["path"] == "src-tauri/capabilities/default.json"
    assert "private" not in str(rows)


def test_skips_dependencies_and_flags_unreadable_sources(tmp_path):
    for folder in [".git", "target", "node_modules", "dist", "vendor"]:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "dep.js").write_text("invoke('ignored')")
    (tmp_path / "corrupt.ts").write_bytes(b"\xff")
    (tmp_path / "large.js").write_bytes(b"invoke('skip')" + bytes(1024 * 1024))
    assert [r["name"] for r in scan(tmp_path)] == ["unreadable", "size-limit"]


def test_skips_links(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "private"
    outside.mkdir()
    (outside / "test.js").write_text("invoke('outside')")
    try:
        (repo / "link.js").symlink_to(outside / "test.js")
        (repo / "linked").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    assert scan(repo) == []
    with pytest.raises(ValueError):
        scan(repo / "linked")


def test_targeted_event_alias_uses_event_name(tmp_path):
    (tmp_path / "ui.mts").write_text(
        """import {emitTo as send} from '@tauri-apps/api/event';
send("ignored", "event:login", {});
send(getWindow(), "event:login", {});
"""
    )
    assert [(r["kind"], r["name"]) for r in scan(tmp_path)] == [
        ("emit", "event:login"),
        ("uncertain", "emit"),
    ]
