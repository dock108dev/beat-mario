"""Synthetic audit evidence: known findings, missing records and tool outages."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

spec = importlib.util.spec_from_file_location(
    "ci_python_audit", Path(__file__).parents[1] / "scripts/ci_python_audit.py"
)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


@pytest.mark.parametrize(
    "payload,code,status",
    [
        ({"dependencies": [{"name": "demo", "vulns": []}]}, 0, "PASS"),
        (
            {"dependencies": [{"name": "demo", "vulns": [{"id": "synthetic"}]}]},
            1,
            "FAIL",
        ),
        ({"dependencies": []}, 0, "UNAVAILABLE"),
        (
            {"dependencies": [{"name": "demo", "skip_reason": "unavailable"}]},
            0,
            "UNAVAILABLE",
        ),
        ({"dependencies": [{"name": "demo", "vulns": []}]}, 2, "UNAVAILABLE"),
        (None, 0, "UNAVAILABLE"),
    ],
)
def test_audit_scope_and_failure_reporting(
    tmp_path, monkeypatch, payload, code, status
):
    output = tmp_path / "result.json"
    monkeypatch.setattr(sys, "argv", ["audit", "--output", str(output)])
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    def run(command, **kwargs):
        if command[0] == "uv":
            Path(command[-1]).write_text("")
        if command[0] == "uvx":
            assert "--disable-pip" in command and "--require-hashes" in command
            if payload is None:
                raise subprocess.TimeoutExpired(command, 240)
            Path(command[-1]).write_text(json.dumps(payload))
        return subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(audit.subprocess, "run", run)
    assert audit.main() == (0 if status == "PASS" else 1)
    result = json.loads(output.read_text())
    assert result["status"] == status
    if status == "UNAVAILABLE":
        assert result["findings"] is None


@pytest.mark.parametrize(
    "other, expected", [([], 0), ([{"id": "another-advisory"}], 1)]
)
def test_source_audit_counts_unfixed_findings(tmp_path, monkeypatch, other, expected):
    output = tmp_path / "result.json"
    monkeypatch.setattr(sys, "argv", ["audit", "--output", str(output)])
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    def run(command, **kwargs):
        if command[0] == "uv":
            Path(command[-1]).write_text(audit.PILLOW_ARCHIVE)
            return subprocess.CompletedProcess(command, 0)
        assert (
            Path(command[command.index("-r") + 1]).read_text() == audit.PILLOW_ANCESTOR
        )
        dependency = {
            "name": "pillow",
            "version": "13.0.0",
            "vulns": [{"id": audit.PILLOW_FIX}, *other],
        }
        Path(command[-1]).write_text(json.dumps({"dependencies": [dependency]}))
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(audit.subprocess, "run", run)
    assert audit.main() == expected
    result = json.loads(output.read_text())
    assert result["findings"] == len(other)
    assert result["pillow_source"]["fixed_in_source"] == audit.PILLOW_FIX


def test_changed_archive_keeps_normal_fail_closed_url_audit(tmp_path):
    requirements = tmp_path / "requirements.txt"
    changed = audit.PILLOW_ARCHIVE.replace("sha256:", "sha256:1")
    requirements.write_text(changed)
    assert not audit.audit_inventory(requirements)
    assert requirements.read_text() == changed


def test_pillow_imagemath_signed_boundary():
    from PIL import Image, ImageMath

    low = Image.new("I", (1, 1), -(2**31))
    minus_one = Image.new("I", (1, 1), -1)
    for operation, expected in [
        (lambda x: x["a"] / x["b"], -(2**31)),
        (lambda x: x["a"] % x["b"], 0),
    ]:
        result = ImageMath.lambda_eval(operation, a=low, b=minus_one)
        assert result.getpixel((0, 0)) == expected
