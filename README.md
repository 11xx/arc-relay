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
Listings show at most 20 compact recent rows by default. Use `--limit`,
`--project`, `--query`, and `--since 2026-01-01T00:00:00Z` to narrow them.
`list --json` returns typed summaries, a total, and `next_offset`. Fetch more
pages only when needed; an explicit `--query` searches titles and bodies.
Ordinary listing reads metadata only. Pages reflect live state, so concurrent
updates can change offset pagination. See the [handoff contract](docs/handoff-contract.md).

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
revision. An identical retry returns the existing receipt. Reading a body
verifies its digest; listing validates metadata identity without opening bodies.
Neither operation creates the store. The store uses mode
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

For a temporary managed runtime, `tunnel-client runtimes connect` can attach
an existing tunnel to the stdio command. For a persistent installation use the
foreground launcher and user-service template below. Run only one supervisor
for a tunnel; stop any managed runtime before starting its systemd service.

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

## User service and credentials

The package installs `arc-relay-runtime` beside `arc-relay`. Its `run` command
executes tunnel-client in the foreground; systemd owns restarts and stops the
whole process group. The stdio child does not inherit the tunnel API-key
environment or the systemd credential-directory variable.

Configuration defaults to `$XDG_CONFIG_HOME/arc-relay/runtime.toml`:

```toml
tunnel_client = "~/.local/share/tunnel-client/VERSION/tunnel-client"
tunnel_id = "tunnel_EXAMPLE"
ai_home = "~/.local/ai"
```

tunnel-client carries a Codex bridge that starts long-lived Codex app-servers,
and each one holds the login found in its Codex home. The runtime therefore
gives tunnel-client a relay-owned `CODEX_HOME` under the runtime directory,
which holds no login, and never passes on the operator's. To give the bridge a
login deliberately, name its home with `codex_home = "/absolute/path"` and sign
in there. The runtime prints the home it chose when it starts.
`arc-relay-runtime doctor` lists each Codex app-server in the
`arc-relay.service` cgroup with the `CODEX_HOME` it runs against, then runs
tunnel-client's own checks.

XDG_AI_HOME in the service environment takes precedence over ai_home. Install
the official pinned tunnel-client binary and verify its release checksum; the
Python package does not download or update it automatically.

The portable systemd unit uses an encrypted, user-scoped credential named
`arc-relay-api-key`. Encrypt it from your secret store without exposing it in
command arguments or writing a plaintext file. The encrypted deployment copy
is not a substitute for the canonical secret store. Rotate it from that source
and restart the service when the key changes. User-scoped systemd credential
support is required for this unit. A manual foreground run can instead receive
CONTROL_PLANE_API_KEY from the environment.

```sh
arc-relay-runtime unit > arc-relay.service
# Install the generated unit, runtime.toml, and encrypted credential through
# the configuration repository that owns the deployment.
systemctl --user daemon-reload
systemctl --user enable --now arc-relay.service
arc-relay-runtime status
journalctl --user -u arc-relay.service
```

The generator accepts `--config`, and `unit --credential` / `--executable`, for
nondefault installation paths. Runtime state and the loopback health URL live
under `$XDG_RUNTIME_DIR/arc-relay` (a user-state fallback is used outside a login
session). The service starts with the user manager; boot without login also
depends on that host's user-manager/linger policy. Network availability and
ChatGPT availability are distinct from local process health.

## Versions

Releases use the publication date as `YYYY.M.D`, without leading zeros.
Additional releases on the same day append a positive integer:
`2026.9.9`, `2026.9.9.1`, `2026.9.9.2`, then `2026.9.10` on the next day.
These are PEP 440 numeric release segments. Do not use a `.0` suffix: it
compares equal to the three-part date and does not identify another release.
Published versions are immutable. This convention names releases; protocol
and storage compatibility are specified by the handoff contract.

## Installation and updates

Use an installed wheel for a service, so checkout edits do not change a live
process unexpectedly. With uv and a checked source revision:

```sh
uv sync --locked
uv run pytest -q
uv run ruff check src tests
uv run ruff format --check src tests
uv build
uv export --locked --no-dev --no-emit-project --no-hashes -o dist/constraints.txt
uv tool install --force --constraints dist/constraints.txt dist/arc_relay-2026.9.25-py3-none-any.whl
```

Use the wheel matching the selected package version. Retain the previous
wheel and constraints for rollback, stop the service for installation, deploy
its unit/configuration from the owning configuration repository, then restart
and check readiness plus a handoff roundtrip. Stored revisions are independent
of the installed package. No automatic update or schema migration runs at boot.
Refresh the developer-mode plugin when tool metadata changes. A future public
plugin would require its own reviewed metadata-release workflow.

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

To exercise actual user-service credential loading with synthetic data, run
`ARC_RELAY_SYSTEMD_TESTS=1 uv run pytest -q tests/test_runtime.py` on a host
with a running user systemd manager and user-scoped credential support.
