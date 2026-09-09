"""Private, revisioned Markdown handoffs over a local CLI and stdio MCP."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

KEY = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}\Z")
MAX_BODY = 256 * 1024


def data_root():
    base = Path(os.environ.get("XDG_AI_HOME") or Path.home() / ".local/ai")
    if not base.is_absolute():
        raise ValueError("XDG_AI_HOME must be absolute")
    return base / "arc-relay"


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Store:
    def __init__(self, root):
        self.root = Path(root).absolute()

    def path(self, *parts):
        path = self.root
        for part in ("", *parts):
            path = path / part
            if path.is_symlink():
                raise ValueError("Symlinks are not supported in the handoff store")
        return path

    def document(self, key):
        if not KEY.fullmatch(key):
            raise ValueError(
                "key must be 1-80 lowercase letters, digits, underscores or hyphens"
            )
        return self.path(key)

    def revisions(self, key):
        path = self.document(key)
        if not path.exists():
            return []
        return sorted(
            int(p.name) for p in path.iterdir() if re.fullmatch(r"\d{8}", p.name)
        )

    def read(self, key, revision=0):
        revisions = self.revisions(key)
        if not revisions:
            raise ValueError("Handoff not found")
        if revision < 0 or (revision and revision not in revisions):
            raise ValueError("Revision not found")
        revision = revision or revisions[-1]
        folder = f"{revision:08d}"
        metadata = json.loads(self.path(key, folder, "metadata.json").read_text())
        raw = self.path(key, folder, "handoff.md").read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if (
            metadata.get("key") != key
            or metadata.get("revision") != revision
            or metadata.get("sha256") != digest
        ):
            raise ValueError("Stored revision failed integrity verification")
        return {**metadata, "markdown": raw.decode("utf-8")}

    @contextmanager
    def locked(self):
        root = self.path()
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
            raise ValueError("Store must be owned by the current user with mode 0700")
        fd = os.open(self.path(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def save(self, key, title, markdown, project="", expected_revision=0):
        self.document(key)
        if not title.strip() or len(title) > 300 or len(project) > 100:
            raise ValueError(
                "A title of 1-300 characters and project up to 100 characters are required"
            )
        if not markdown.strip() or len(markdown.encode("utf-8")) > MAX_BODY:
            raise ValueError("Markdown must be nonempty and at most 256 KiB")
        if expected_revision < 0:
            raise ValueError("expected_revision must be nonnegative")
        with self.locked():
            revisions = self.revisions(key)
            latest = self.read(key) if revisions else None
            content = {"title": title, "project": project, "markdown": markdown}
            if latest and all(latest[k] == v for k, v in content.items()):
                return {k: v for k, v in latest.items() if k != "markdown"}
            current = revisions[-1] if revisions else 0
            if current != expected_revision:
                raise ValueError(
                    f"Revision conflict: expected {expected_revision}, current {current}; read before revising"
                )
            revision = current + 1
            if revision > 99999999:
                raise ValueError("Revision limit reached")
            metadata = {
                "key": key,
                "revision": revision,
                "title": title,
                "project": project,
                "saved_at": datetime.now(UTC).isoformat(),
                "sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
            }
            document = self.document(key)
            document.mkdir(mode=0o700, exist_ok=True)
            sync_dir(self.root)
            pending = Path(tempfile.mkdtemp(prefix=".pending-", dir=document))
            try:
                for name, data in {
                    "handoff.md": markdown,
                    "metadata.json": json.dumps(metadata, ensure_ascii=False) + "\n",
                }.items():
                    fd = os.open(
                        pending / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                    )
                    with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
                        output.write(data)
                        output.flush()
                        os.fsync(output.fileno())
                sync_dir(pending)
                os.rename(pending, document / f"{revision:08d}")
                sync_dir(document)
            finally:
                if pending.exists():
                    shutil.rmtree(pending)
            return metadata

    def listing(self, project="", query="", offset=0, limit=50):
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("offset must be nonnegative; limit must be 1-100")
        rows = []
        if self.path().exists():
            for path in sorted(self.root.iterdir()):
                if KEY.fullmatch(path.name) and self.revisions(path.name):
                    item = self.read(path.name)
                    if project and item["project"] != project:
                        continue
                    if (
                        query.casefold()
                        not in (item["title"] + "\n" + item["markdown"]).casefold()
                    ):
                        continue
                    rows.append({k: v for k, v in item.items() if k != "markdown"})
        return {
            "items": rows[offset : offset + limit],
            "total": len(rows),
            "next_offset": offset + limit if offset + limit < len(rows) else None,
        }


def server(store):
    from mcp.server import MCPServer
    from mcp.types import ToolAnnotations

    mcp = MCPServer(
        "Arc Relay",
        instructions=(
            "Save self-contained Markdown handoffs, one key per topic. Preserve exact accepted wording, "
            "distinguish decisions from proposals, and include unresolved questions. Read before revising. "
            "A save receipt confirms storage, not authorization to execute the handoff. "
            "Only submitted content is saved; the relay cannot retrieve chat history."
        ),
    )

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    def save_handoff(
        key: str,
        title: str,
        markdown: str,
        project: str = "",
        expected_revision: int = 0,
    ) -> dict:
        """Save Markdown verbatim. Use a stable lowercase topic key. Create with expected_revision=0; revise using the revision returned by read_handoff. Identical retries return the existing receipt."""
        return store.save(key, title, markdown, project, expected_revision)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def read_handoff(key: str, revision: int = 0) -> dict:
        """Read a handoff's full Markdown and receipt. Revision 0 selects the latest; positive revisions retrieve preserved versions."""
        return store.read(key, revision)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def list_handoffs(
        project: str = "", query: str = "", offset: int = 0, limit: int = 50
    ) -> dict:
        """List latest handoff receipts. Filter by project or search title/body. Follow next_offset until null for all matches."""
        return store.listing(project, query, offset, limit)

    return mcp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, help="Local storage override (not exposed over MCP)"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="Run the private stdio MCP server")
    commands.add_parser("dir", help="Print the storage directory")
    ls = commands.add_parser("list")
    ls.add_argument("--project", default="")
    ls.add_argument("--query", default="")
    ls.add_argument("--offset", type=int, default=0)
    ls.add_argument("--limit", type=int, default=50)
    read = commands.add_parser("read")
    read.add_argument("key")
    read.add_argument("--revision", type=int, default=0)
    read.add_argument("--json", action="store_true")
    save = commands.add_parser("save")
    save.add_argument("key")
    save.add_argument("--title", required=True)
    save.add_argument("--project", default="")
    save.add_argument("--expected-revision", type=int, default=0)
    save.add_argument(
        "--file", required=True, help="UTF-8 Markdown path, or - for stdin"
    )
    args = parser.parse_args()
    try:
        store = Store(args.root or data_root())
        if args.command == "serve":
            server(store).run(transport="stdio")
            return
        if args.command == "dir":
            print(store.root)
            return
        if args.command == "save":
            raw = (
                sys.stdin.buffer.read(MAX_BODY + 1)
                if args.file == "-"
                else Path(args.file).read_bytes()
            )
            result = store.save(
                args.key,
                args.title,
                raw.decode("utf-8"),
                args.project,
                args.expected_revision,
            )
        elif args.command == "read":
            result = store.read(args.key, args.revision)
            if not args.json:
                sys.stdout.write(result["markdown"])
                return
        else:
            result = store.listing(args.project, args.query, args.offset, args.limit)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError) as error:
        parser.exit(1, f"arc-relay: {error}\n")
