import subprocess
import sys
import tomllib
from datetime import date
from itertools import pairwise
from pathlib import Path

from packaging.version import Version


def manifest_version():
    manifest = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    return manifest["project"]["version"]


def test_release_uses_a_real_date_and_optional_positive_same_day_counter():
    raw = manifest_version()
    parsed = Version(raw)
    fields = raw.split(".")
    assert len(fields) in {3, 4}
    assert all(
        field.isascii() and field.isdecimal() and str(int(field)) == field
        for field in fields
    )
    assert len(fields[0]) == 4
    date(*map(int, fields[:3]))
    assert len(fields) == 3 or int(fields[3]) > 0
    assert (
        not parsed.is_prerelease and not parsed.is_postrelease and parsed.local is None
    )
    assert str(parsed) == raw


def test_pep440_orders_same_day_releases_before_the_next_date():
    ordered = ["2026.9.9", "2026.9.9.1", "2026.9.9.2", "2026.9.9.10", "2026.9.10"]
    versions = [Version(value) for value in ordered]
    assert all(a < b for a, b in pairwise(versions))
    assert Version("2026.9.9.0") == Version("2026.9.9")


def test_both_cli_entrypoints_report_the_manifest_version():
    for module in ["arc_relay", "arc_relay.runtime"]:
        code = f"from {module} import main; main()"
        result = subprocess.run(
            [sys.executable, "-c", code, "--version"],
            check=True,
            capture_output=True,
            text=True,
        )
        assert result.stdout.strip().endswith(" " + manifest_version())
