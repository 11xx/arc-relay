"""Run the private tunnel in the foreground for a service supervisor."""

import argparse
import json
import os
import re
import shlex
import sys
import tempfile
import tomllib
import urllib.parse
import urllib.request
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path

PROC = Path("/proc")
SERVICE = "arc-relay.service"


def xdg_path(variable, fallback):
    path = Path(os.environ.get(variable) or Path.home() / fallback)
    if not path.is_absolute():
        raise ValueError(f"{variable} must be absolute")
    return path


def config_path():
    return xdg_path("XDG_CONFIG_HOME", ".config") / "arc-relay/runtime.toml"


def runtime_directory():
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base and not Path(base).is_absolute():
        raise ValueError("XDG_RUNTIME_DIR must be absolute")
    return (
        Path(base) / "arc-relay"
        if base
        else xdg_path("XDG_STATE_HOME", ".local/state") / "arc-relay/runtime"
    )


def load_config(path):
    config = tomllib.loads(path.read_text())
    if not re.fullmatch(r"tunnel_[a-zA-Z0-9]+", config.get("tunnel_id", "")):
        raise ValueError("A valid tunnel_id is required")
    binary = Path(config["tunnel_client"]).expanduser()
    if (
        not binary.is_absolute()
        or not binary.is_file()
        or not os.access(binary, os.X_OK)
    ):
        raise ValueError("tunnel_client must name an executable absolute path")
    return config, binary


def codex_home(config, root):
    """The Codex home tunnel-client's Codex bridge runs against.

    The bridge starts long-lived Codex app-servers that hold whatever login
    their home carries, so the relay never lends it the operator's own. A
    relay-owned directory holds no login unless one is made there;
    `codex_home` in the configuration names a different home explicitly.
    """
    configured = config.get("codex_home")
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute():
            raise ValueError("codex_home must be absolute")
        return path
    path = root / "codex"
    path.mkdir(exist_ok=True, mode=0o700)
    return path


def codex_app_servers():
    """Codex app-servers in the relay service's cgroup, with their CODEX_HOME."""
    found = []
    for entry in sorted(PROC.iterdir(), key=lambda path: path.name):
        if not entry.name.isdecimal():
            continue
        try:
            cgroups = (entry / "cgroup").read_text().splitlines()
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if not any(SERVICE in line.split("/") for line in cgroups):
            continue
        if b"app-server" not in argv or not any(
            Path(os.fsdecode(arg)).name.startswith("codex") for arg in argv
        ):
            continue
        try:
            environ = (entry / "environ").read_bytes().split(b"\0")
            home = next(
                (
                    os.fsdecode(item.removeprefix(b"CODEX_HOME="))
                    for item in environ
                    if item.startswith(b"CODEX_HOME=")
                ),
                "unset (Codex falls back to the user's default home)",
            )
        except OSError:
            home = "unreadable"
        found.append((int(entry.name), home))
    return found


def credential_reference():
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if directory:
        path = Path(directory) / "arc-relay-api-key"
        if not path.is_file():
            raise ValueError("The service credential arc-relay-api-key is missing")
        return f"file:{path}"
    if os.environ.get("CONTROL_PLANE_API_KEY"):
        return "env:CONTROL_PLANE_API_KEY"
    raise ValueError(
        "Use the systemd service credential or supply CONTROL_PLANE_API_KEY"
    )


def profile(config, root, credential):
    command = shlex.join(
        [
            "/usr/bin/env",
            "-u",
            "CONTROL_PLANE_API_KEY",
            "-u",
            "CREDENTIALS_DIRECTORY",
            sys.executable,
            "-m",
            "arc_relay",
            "serve",
        ]
    )
    return {
        "config_version": 1,
        "admin_ui": {"open_browser": False},
        "control_plane": {
            "base_url": "https://api.openai.com",
            "tunnel_id": config["tunnel_id"],
            "api_key": credential,
        },
        "health": {"listen_addr": "127.0.0.1:0", "url_file": str(root / "health.url")},
        "log": {"format": "json", "level": "info"},
        "mcp": {"commands": [{"channel": "main", "command": command}]},
    }


def write_profile(root, content):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (
        root.is_symlink()
        or root.stat().st_mode & 0o077
        or root.stat().st_uid != os.getuid()
    ):
        raise ValueError("Runtime directory must be owned by this user with mode 0700")
    target = root / "tunnel.json"
    with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False) as handle:
        pending = Path(handle.name)
        json.dump(content, handle)
    try:
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)
    return target


def status():
    base = (runtime_directory() / "health.url").read_text().strip()
    parsed = urllib.parse.urlsplit(base)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Health URL must be a loopback HTTP origin")
    with urllib.request.urlopen(base.rstrip("/") + "/readyz", timeout=3) as response:
        ready = response.status == 200 and response.read(64).strip() == b"ready"
    return {"ready": ready, "ui_url": base.rstrip("/") + "/ui"}


def unit(executable, config, credential):
    for path in (executable, config, credential):
        if any(ord(character) < 32 for character in str(path)):
            raise ValueError("Unit paths cannot contain control characters")

    def quote(path):
        return (
            '"'
            + str(path).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
            + '"'
        )

    template = files("arc_relay").joinpath("arc-relay.service").read_text()
    return (
        template.replace("@EXECUTABLE@", quote(executable))
        .replace("@CONFIG@", quote(config))
        .replace("@CREDENTIAL@", f"arc-relay-api-key:{credential}".replace("%", "%%"))
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + version("arc-relay")
    )
    parser.add_argument(
        "--config", type=Path, help="Default: $XDG_CONFIG_HOME/arc-relay/runtime.toml"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser(
        "run", help="Foreground tunnel process; systemd owns restart behavior"
    )
    sub.add_parser(
        "doctor",
        help="List the service's Codex app-servers; validate the tunnel configuration",
    )
    sub.add_parser("status", help="Check the local readiness endpoint")
    render = sub.add_parser("unit", help="Print a portable user-service unit")
    render.add_argument(
        "--executable", type=Path, default=Path.home() / ".local/bin/arc-relay-runtime"
    )
    render.add_argument(
        "--credential",
        type=Path,
        help="Default: $XDG_STATE_HOME/arc-relay/runtime-key.cred",
    )
    args = parser.parse_args()
    try:
        args.config = args.config or config_path()
        if args.command == "unit":
            credential = args.credential or (
                xdg_path("XDG_STATE_HOME", ".local/state")
                / "arc-relay/runtime-key.cred"
            )
            print(unit(args.executable, args.config, credential), end="")
            return
        if args.command == "status":
            result = status()
            print(json.dumps(result))
            raise SystemExit(0 if result["ready"] else 1)
        config, binary = load_config(args.config)
        root = runtime_directory()
        path = write_profile(root, profile(config, root, credential_reference()))
        environment = os.environ.copy()
        if config.get("ai_home") and not environment.get("XDG_AI_HOME"):
            ai_home = Path(config["ai_home"]).expanduser()
            if not ai_home.is_absolute():
                raise ValueError("ai_home must be absolute")
            environment["XDG_AI_HOME"] = str(ai_home)
        environment["CODEX_HOME"] = str(codex_home(config, root))
        print(
            f"arc-relay-runtime: Codex bridge home {environment['CODEX_HOME']}",
            file=sys.stderr,
            flush=True,
        )
        if args.command == "doctor":
            servers = codex_app_servers()
            for pid, home in servers:
                print(
                    f"arc-relay-runtime: Codex app-server pid {pid} in {SERVICE}: "
                    f"CODEX_HOME {home}",
                    file=sys.stderr,
                )
            if not servers:
                print(
                    f"arc-relay-runtime: no Codex app-server in {SERVICE}",
                    file=sys.stderr,
                )
            sys.stderr.flush()
        os.execve(
            str(binary), [str(binary), args.command, "--config", str(path)], environment
        )
    except (OSError, ValueError, KeyError) as error:
        parser.exit(78, f"arc-relay-runtime: {error}\n")
