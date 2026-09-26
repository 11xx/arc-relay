import asyncio
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
from mcp import Client, StdioServerParameters

from arc_relay import Store, data_root


def test_xdg_and_default(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_AI_HOME", raising=False)
    assert data_root() == tmp_path / ".local/ai/arc-relay"
    monkeypatch.setenv("XDG_AI_HOME", str(tmp_path / "ai"))
    assert data_root() == tmp_path / "ai/arc-relay"
    monkeypatch.setenv("XDG_AI_HOME", "relative")
    with pytest.raises(ValueError):
        data_root()


def test_cli_preserves_bytes_and_revisions(tmp_path):
    env = {**os.environ, "XDG_AI_HOME": str(tmp_path / "ai")}

    def cli(*args, text=None):
        return subprocess.run(
            [sys.executable, "-m", "arc_relay", *args],
            input=text,
            capture_output=True,
            env=env,
            check=False,
        )

    body = "# Decisão\r\n\r\nExact: arcs.\n".encode()
    args = ["save", "arc-framing", "--title", "Framing", "--file", "-"]
    first = cli(*args, text=body)
    assert first.returncode == 0, first.stderr
    assert json.loads(first.stdout)["revision"] == 1
    assert cli("read", "arc-framing").stdout == body
    assert json.loads(cli(*args, text=body).stdout)["revision"] == 1
    assert cli(*args, text=b"# Changed\n").returncode == 1
    assert cli(*args, "--expected-revision", "1", text=b"# Changed\n").returncode == 0
    assert cli("read", "arc-framing", "--revision", "1").stdout == body
    assert cli("read", "arc-framing").stdout == b"# Changed\n"


def test_store_boundaries_and_integrity(tmp_path):
    store = Store(tmp_path / "store")
    assert store.listing()["total"] == 0
    assert not store.root.exists()
    for key in ["../escape", "/absolute", ".hidden", "a/b"]:
        with pytest.raises(ValueError):
            store.save(key, "Title", "# Body")
    store.save("valid", "Title", "# Body")
    assert store.root.stat().st_mode & 0o777 == 0o700
    (store.root / "escape").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        store.save("escape", "Title", "# Body")
    (store.root / "valid/00000001/handoff.md").write_text("tampered")
    with pytest.raises(ValueError, match="integrity"):
        store.read("valid")


def test_concurrent_updates_and_pagination(tmp_path):
    store = Store(tmp_path / "store")
    store.save("topic", "Title", "# Original")

    def update(i):
        try:
            return store.save("topic", "Title", f"# Edit {i}", expected_revision=1)
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(update, [1, 2]))
    assert sum(r is not None for r in results) == 1
    assert store.read("topic", 1)["markdown"] == "# Original"
    store.save("another", "Second topic", "# Other", project="arc")
    assert store.listing(project="arc")["total"] == 1
    assert store.listing(query="other")["total"] == 1
    assert store.listing(limit=1)["next_offset"] == 1
    assert store.listing(offset=1, limit=1)["next_offset"] is None


def test_real_stdio_mcp(tmp_path):
    async def run():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "arc_relay", "serve"],
            env={**os.environ, "XDG_AI_HOME": str(tmp_path / "ai")},
        )
        async with Client(params) as client:
            tools = await client.list_tools()
            assert {t.name for t in tools.tools} == {
                "save_handoff",
                "read_handoff",
                "list_handoffs",
            }
            assert all(tool.output_schema for tool in tools.tools)
            for name in ["topic-one", "topic-two"]:
                saved = await client.call_tool(
                    "save_handoff",
                    {"key": name, "title": name, "markdown": "# Exact arcs.\n"},
                )
                assert not saved.is_error
                assert saved.structured_content["revision"] == 1
                assert json.loads(saved.content[0].text)["revision"] == 1
            read = await client.call_tool("read_handoff", {"key": "topic-one"})
            assert json.loads(read.content[0].text)["markdown"] == "# Exact arcs.\n"
            revised = await client.call_tool(
                "save_handoff",
                {
                    "key": "topic-one",
                    "title": "topic-one",
                    "markdown": "# Decision\n",
                    "expected_revision": 1,
                },
            )
            assert json.loads(revised.content[0].text)["revision"] == 2
            stale = await client.call_tool(
                "save_handoff",
                {
                    "key": "topic-one",
                    "title": "topic-one",
                    "markdown": "# Stale\n",
                    "expected_revision": 1,
                },
            )
            assert stale.is_error
            bad = await client.call_tool("read_handoff", {"key": "../outside"})
            assert bad.is_error
            assert (
                Store(tmp_path / "ai/arc-relay").read("topic-one")["markdown"]
                == "# Decision\n"
            )

    asyncio.run(run())


def test_cli_listing_does_not_read_unrelated_bodies(tmp_path):
    root = tmp_path / "store"
    store = Store(root)
    store.save("wanted", "Wanted", "# Included", project="a")
    store.save("unrelated", "Unrelated", "# Do not read", project="b")
    (root / "unrelated/00000001/handoff.md").rename(
        root / "unrelated/00000001/unavailable.md"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "arc_relay",
            "--root",
            str(root),
            "list",
            "--project",
            "a",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "wanted" in result.stdout and "unrelated" not in result.stdout


def test_recent_compact_pages_and_since(tmp_path):
    store = Store(tmp_path / "store")
    for number in range(25):
        key = f"topic-{number:02d}"
        store.save(key, f"Topic {number}", "# Content")
        path = store.root / key / "00000001/metadata.json"
        metadata = json.loads(path.read_text())
        metadata["saved_at"] = f"2026-09-09T00:{number:02d}:00+00:00"
        path.write_text(json.dumps(metadata))
    result = store.listing()
    assert len(result["items"]) == 20
    assert result["total"] == 25 and result["next_offset"] == 20
    assert result["items"][0]["key"] == "topic-24"
    assert all(
        "sha256" not in item and "markdown" not in item for item in result["items"]
    )
    assert len(store.listing(offset=20)["items"]) == 5
    assert store.listing(since="2026-09-09T00:23:00Z")["total"] == 2
    assert store.listing(since="2026-09-08T21:23:00-03:00")["total"] == 2
    with pytest.raises(ValueError, match="timezone"):
        store.listing(since="2026-09-09")


def test_title_search_does_not_open_body_and_cli_json(tmp_path):
    store = Store(tmp_path / "store")
    store.save("visible", "Find Me", "# Secret text")
    (store.root / "visible/00000001/handoff.md").unlink()
    assert store.listing(query="find me")["total"] == 1
    assert store.listing(query="secret")["total"] == 0
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "arc_relay",
            "--root",
            str(store.root),
            "list",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout)["items"][0]["key"] == "visible"


def test_one_invalid_document_does_not_hide_the_rest(tmp_path):
    store = Store(tmp_path / "store")
    store.save("healthy", "Healthy", "# Keep listing me")
    store.save("broken", "Broken", "# Keep listing me")
    store.save("tampered", "Tampered", "# Keep listing me")
    (store.root / "broken/00000001/metadata.json").write_text("{}")
    (store.root / "tampered/00000001/handoff.md").write_text("# Rewritten")
    assert [item["key"] for item in store.listing()["items"]] == [
        "tampered",
        "healthy",
    ]
    assert [item["key"] for item in store.listing(query="keep")["items"]] == ["healthy"]
    with pytest.raises(ValueError):
        store.read("broken")
