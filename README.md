# Arc Relay

A private Markdown handoff store shared by web chats and local coding agents.
Save one document per topic, preserve exact decisions, and retrieve it from a
fresh chat or local session. The relay stores submitted content; it does not
export conversations, interpret Arc schemas, or execute handoff instructions.

## Local use

Install Python 3.11+ and uv, then run `uv sync --locked` in this checkout.

```sh
uv run arc-relay dir
uv run arc-relay save parser-idea --title 'Parser diagnostics' --project parser --file idea.md
uv run arc-relay list --project parser
uv run arc-relay read parser-idea
uv run arc-relay save parser-idea --title 'Parser diagnostics' --project parser --expected-revision 1 --file revised.md
uv run arc-relay read parser-idea --revision 1
```

Use `--file -` for stdin and `read --json` for Markdown plus its receipt.
Listings include the total and `next_offset`; follow it with `--offset` for
all matching documents. `--query` searches the latest title and body.

## Storage

The root is `$XDG_AI_HOME/arc-relay`, defaulting to `~/.local/ai/arc-relay` when
XDG_AI_HOME is absent or empty. A configured XDG_AI_HOME must be absolute.
`--root` overrides storage for a local invocation, including isolated tests.
No path argument is exposed to MCP callers.

```text
arc-relay/
  .lock
  parser-idea/
    00000001/
      handoff.md
      metadata.json
    00000002/
      handoff.md
      metadata.json
```

Each save publishes an immutable revision directory containing the exact
UTF-8 Markdown and a receipt with its key, revision, title, project, UTC save
time, and SHA-256. Files are flushed before publication. A private store lock
serializes saves, and a changed document requires the expected current
revision. An identical retry returns the existing receipt. Read operations
verify the stored digest and never create the store. The store uses mode
0700, files use 0600, and symlinks within the store are refused. Linux/POSIX
filesystem semantics are required.

Keys are 1-80 lowercase letters, digits, underscores or hyphens. Markdown is
limited to 256 KiB per revision. Revisions accumulate until the owner manages
the files locally; there is no automatic retention or backup service. Treat
revision files as immutable and use save to edit. Interrupted unpublished
`.pending-*` directories are ignored; an operator may remove them while the
server is stopped. A local process with the same user's privileges is trusted.

## Connect web ChatGPT

The MCP server speaks stdio:

```sh
uv run arc-relay serve
```

Its tools are `save_handoff`, `list_handoffs`, and `read_handoff`. Local
process access is the stdio access boundary; the server has no HTTP listener.

For a private web connection, use OpenAI's official
[Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels).
Create a tunnel associated with the intended ChatGPT workspace. Install the
official tunnel-client release and verify its published checksum. Its runtime
key principal needs Tunnels Read + Use; an admin key is not a runtime key.
Keep credentials in a local secret store, outside this repository and the
handoff store. Consult `tunnel-client help quickstart` for credential references.

A managed runtime can attach an existing tunnel:

```sh
tunnel-client runtimes connect --alias arc-relay --profile arc-relay \
  --tunnel-id tunnel_EXAMPLE \
  --runtime-api-key env:CONTROL_PLANE_API_KEY \
  --mcp-command '/path/to/arc-relay/.venv/bin/arc-relay serve'
tunnel-client runtimes status arc-relay --json
```

Supply CONTROL_PLANE_API_KEY through the credential store before launching;
never paste its value into a chat or a command argument. Ensure the managed
runtime receives the intended XDG_AI_HOME, or use the relay's explicit local
`--root /path/to/data/arc-relay` before `serve`. Verify the generated runtime's
access restrictions before connecting it to a workspace.

In web ChatGPT, enable Developer mode and create an app using the Tunnel
connection. Select the associated tunnel while the runtime is running. Check
that the app discovers exactly the three handoff tools. Only users authorized
to use that tunnel should have access. The PC and tunnel must remain online;
there is no offline queue in this store.

Try saving two separate topic documents, reading them locally, revising one
with its receipt's revision, and reading the older revision. Preserve an exact
sentence in the trial and compare the retrieved bytes. A successful local MCP
test does not establish that the web account is connected.

A useful chat instruction is: "Save each settled topic as a self-contained
Markdown handoff. Keep accepted exact wording verbatim, separate decisions
from proposals, list unresolved questions, and return the saved key and
revision. Read an existing document before revising it."

## Development

```sh
uv run pytest -q
uv run ruff check src tests
uv run ruff format --check src tests
uv build
```

Tests exercise the CLI and a real stdio MCP subprocess, revision conflicts,
retries, concurrent saves, permissions, path boundaries, and integrity checks.
The relay makes no model-inference API calls. Tunnel availability, credentials,
ChatGPT confirmations, and account limits are outside its storage contract.
