import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from arc_relay.runtime import unit


def test_foreground_runtime_uses_service_credential(tmp_path):
    binary = tmp_path / "tunnel-client"
    binary.write_text(
        "#!"
        + sys.executable
        + "\n"
        + """import json,os,sys
profile=json.load(open(sys.argv[-1]))
print(json.dumps({"verb":sys.argv[1],"profile":profile,"key_in_environment":"CONTROL_PLANE_API_KEY" in os.environ,"codex_home":os.environ.get("CODEX_HOME")}))
"""
    )
    binary.chmod(0o755)
    config = tmp_path / "runtime.toml"
    config.write_text(f'tunnel_id = "tunnel_synthetic"\ntunnel_client = "{binary}"\n')
    creds = tmp_path / "credentials"
    creds.mkdir()
    (creds / "arc-relay-api-key").write_text("synthetic-secret")
    env = {k: v for k, v in os.environ.items() if k != "CONTROL_PLANE_API_KEY"}
    env.update(CREDENTIALS_DIRECTORY=str(creds), XDG_RUNTIME_DIR=str(tmp_path / "run"))
    code = "from arc_relay.runtime import main; main()"
    result = subprocess.run(
        [sys.executable, "-c", code, "--config", str(config), "run"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "synthetic-secret" not in result.stdout + result.stderr
    output = json.loads(result.stdout)
    assert output["verb"] == "run" and not output["key_in_environment"]
    profile = output["profile"]
    assert profile["control_plane"]["api_key"] == f"file:{creds}/arc-relay-api-key"
    command = shlex.split(profile["mcp"]["commands"][0]["command"])
    assert command[:5] == [
        "/usr/bin/env",
        "-u",
        "CONTROL_PLANE_API_KEY",
        "-u",
        "CREDENTIALS_DIRECTORY",
    ]
    assert command[-3:] == ["-m", "arc_relay", "serve"]
    generated = tmp_path / "run/arc-relay/tunnel.json"
    assert generated.stat().st_mode & 0o777 == 0o600


def fake_tunnel_client(tmp_path):
    binary = tmp_path / "tunnel-client"
    binary.write_text(
        "#!"
        + sys.executable
        + "\nimport json,os\nprint(json.dumps({'codex_home': os.environ.get('CODEX_HOME')}))\n"
    )
    binary.chmod(0o755)
    return binary


def run_with_config(tmp_path, config_text):
    config = tmp_path / "runtime.toml"
    config.write_text(config_text)
    env = {k: v for k, v in os.environ.items() if k != "CREDENTIALS_DIRECTORY"}
    env.update(
        CONTROL_PLANE_API_KEY="synthetic-secret",
        XDG_RUNTIME_DIR=str(tmp_path / "run"),
        CODEX_HOME=str(tmp_path / "operator-codex"),
    )
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from arc_relay.runtime import main; main()",
            "--config",
            str(config),
            "run",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_codex_bridge_never_inherits_the_operator_codex_home(tmp_path):
    binary = fake_tunnel_client(tmp_path)
    result = run_with_config(
        tmp_path, f'tunnel_id = "tunnel_synthetic"\ntunnel_client = "{binary}"\n'
    )
    assert result.returncode == 0, result.stderr
    relay_home = tmp_path / "run/arc-relay/codex"
    assert json.loads(result.stdout)["codex_home"] == str(relay_home)
    assert relay_home.is_dir() and relay_home.stat().st_mode & 0o777 == 0o700
    assert f"Codex bridge home {relay_home}" in result.stderr


def test_configured_codex_home_is_used_as_named(tmp_path):
    binary = fake_tunnel_client(tmp_path)
    chosen = tmp_path / "bridge-codex"
    result = run_with_config(
        tmp_path,
        f'tunnel_id = "tunnel_synthetic"\ntunnel_client = "{binary}"\n'
        f'codex_home = "{chosen}"\n',
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["codex_home"] == str(chosen)


def test_relative_codex_home_is_refused(tmp_path):
    binary = fake_tunnel_client(tmp_path)
    result = run_with_config(
        tmp_path,
        f'tunnel_id = "tunnel_synthetic"\ntunnel_client = "{binary}"\n'
        'codex_home = "relative/codex"\n',
    )
    assert result.returncode == 78
    assert "codex_home must be absolute" in result.stderr


def test_missing_credential_fails_without_starting(tmp_path):
    binary = Path("/usr/bin/false")
    config = tmp_path / "runtime.toml"
    config.write_text(f'tunnel_id="tunnel_example"\ntunnel_client="{binary}"\n')
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"CONTROL_PLANE_API_KEY", "CREDENTIALS_DIRECTORY"}
    }
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from arc_relay.runtime import main; main()",
            "--config",
            str(config),
            "run",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 78
    assert "service credential" in result.stderr


def test_unit_quotes_paths_and_keeps_one_supervisor():
    output = unit(
        "/home/example/100% tools/runtime",
        "/home/example/runtime.toml",
        "/home/example/key.cred",
    )
    assert "100%% tools/runtime" in output
    assert "LoadCredentialEncrypted=arc-relay-api-key:/home/example/key.cred" in output
    assert "Restart=on-failure" in output
    assert "runtimes connect" not in output


def test_systemd_loads_rendered_credential(tmp_path):
    import uuid

    import pytest

    if os.environ.get("ARC_RELAY_SYSTEMD_TESTS") != "1":
        pytest.skip("Requires a running user systemd manager and credential support")
    credential = tmp_path / "key.cred"
    subprocess.run(
        [
            "systemd-creds",
            "encrypt",
            "--user",
            "--name=arc-relay-api-key",
            "-",
            str(credential),
        ],
        input=b"synthetic-service-probe",
        capture_output=True,
        check=True,
    )
    text = unit("/usr/bin/true", "/unused/config", credential)
    directive = next(
        line
        for line in text.splitlines()
        if line.startswith("LoadCredentialEncrypted=")
    )
    result = subprocess.run(
        [
            "systemd-run",
            "--user",
            "--wait",
            "--pipe",
            "--collect",
            "--unit=arc-relay-probe-" + uuid.uuid4().hex[:10],
            "-p",
            directive,
            sys.executable,
            "-c",
            "import os,pathlib; assert (pathlib.Path(os.environ['CREDENTIALS_DIRECTORY'])/'arc-relay-api-key').stat().st_size > 0",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_relative_xdg_directories_exit_with_configuration_status(tmp_path):
    for variable, command in [
        ("XDG_CONFIG_HOME", "run"),
        ("XDG_CONFIG_HOME", "unit"),
        ("XDG_STATE_HOME", "unit"),
    ]:
        env = {**os.environ, variable: "relative/directory"}
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from arc_relay.runtime import main; main()",
                command,
            ],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 78, (variable, command, result.stderr)
        assert f"{variable} must be absolute" in result.stderr


def fake_process(proc, pid, cgroup, argv, environ=None):
    entry = proc / str(pid)
    entry.mkdir(parents=True)
    (entry / "cgroup").write_text(f"0::{cgroup}\n")
    (entry / "cmdline").write_bytes(b"\0".join(arg.encode() for arg in argv) + b"\0")
    if environ is not None:
        (entry / "environ").write_bytes(
            b"".join(f"{k}={v}\0".encode() for k, v in environ.items())
        )


def test_doctor_names_codex_app_servers_in_the_relay_cgroup(
    tmp_path, monkeypatch, capsys
):
    from arc_relay import runtime

    service = "/user.slice/user-1000.slice/user@1000.service/app.slice"
    proc = tmp_path / "proc"
    fake_process(
        proc,
        101,
        f"{service}/arc-relay.service",
        ["/opt/codex/bin/codex", "app-server"],
        {"PATH": "/usr/bin", "CODEX_HOME": "/srv/bridge-codex"},
    )
    fake_process(
        proc,
        102,
        f"{service}/arc-relay.service",
        ["/opt/codex/bin/codex", "app-server"],
    )
    fake_process(
        proc,
        103,
        f"{service}/other.service",
        ["/opt/codex/bin/codex", "app-server"],
        {"CODEX_HOME": "/home/example/.codex"},
    )
    fake_process(proc, 104, f"{service}/arc-relay.service", ["tunnel-client", "run"])
    fake_process(
        proc,
        105,
        f"{service}/arc-relay.service",
        ["/usr/bin/node", "/opt/codex/codex.js", "app-server"],
        {"PATH": "/usr/bin"},
    )
    (proc / "self").mkdir()
    monkeypatch.setattr(runtime, "PROC", proc)
    binary = fake_tunnel_client(tmp_path)
    config = tmp_path / "runtime.toml"
    config.write_text(f'tunnel_id = "tunnel_synthetic"\ntunnel_client = "{binary}"\n')
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "synthetic-secret")
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    executed = []
    monkeypatch.setattr(runtime.os, "execve", lambda *call: executed.append(call))
    monkeypatch.setattr(
        sys, "argv", ["arc-relay-runtime", "--config", str(config), "doctor"]
    )
    runtime.main()
    report = capsys.readouterr().err
    assert executed and executed[0][1][1] == "doctor"
    assert (
        "Codex app-server pid 101 in arc-relay.service: CODEX_HOME /srv/bridge-codex"
        in report
    )
    assert (
        "Codex app-server pid 102 in arc-relay.service: CODEX_HOME unreadable" in report
    )
    assert "Codex app-server pid 105 in arc-relay.service: CODEX_HOME unset" in report
    assert "103" not in report and "104" not in report


def test_doctor_reports_when_no_codex_app_server_runs(tmp_path, monkeypatch, capsys):
    from arc_relay import runtime

    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(runtime, "PROC", tmp_path / "proc")
    binary = fake_tunnel_client(tmp_path)
    config = tmp_path / "runtime.toml"
    config.write_text(f'tunnel_id = "tunnel_synthetic"\ntunnel_client = "{binary}"\n')
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "synthetic-secret")
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(runtime.os, "execve", lambda *call: None)
    monkeypatch.setattr(
        sys, "argv", ["arc-relay-runtime", "--config", str(config), "doctor"]
    )
    runtime.main()
    assert "no Codex app-server in arc-relay.service" in capsys.readouterr().err
