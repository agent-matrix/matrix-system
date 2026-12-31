import json
import logging
import os
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from typer.testing import CliRunner

from matrix_system.api.client import MatrixClient
from matrix_system.api.run_status import STAGES, project, read_status
from matrix_system.cli import main
from matrix_system.utils.config import Config

PENDING = {
    "schema_version": "2.0", "run_id": "job1", "stage": "verifying",
    "worker_status": "completed", "verification": {"status": "pending"},
}
PASS = {"status": "pass", "run_id": "job1", "reference": "sha256:" + "a" * 64}


@pytest.fixture
def profile(monkeypatch):
    monkeypatch.setenv("MATRIX_OS_STATUS_URL", "https://os.invalid/reads")
    monkeypatch.setenv("MATRIX_OS_STATUS_TOKEN", "local-only")
    config = Config(timeout=7, api_token="unrelated-hub-token")
    client = MatrixClient(config=config)
    client.client.close()
    return client


def test_one_cli_read_no_installer_or_submit(profile, monkeypatch):
    calls = []

    def serve(req):
        calls.append(req)
        assert req.method == "GET" and str(req.url) == "https://os.invalid/reads/job1"
        assert req.headers["authorization"] == "Bearer local-only"
        assert req.headers["x-matrix-status-versions"] == "2.0,1.0"
        assert req.extensions["timeout"]["read"] == 7
        return httpx.Response(200, json=PENDING)

    profile.client = httpx.Client(transport=httpx.MockTransport(serve), timeout=profile.config.timeout)
    monkeypatch.setattr(main, "MatrixClient", lambda config: profile)
    spawn = Mock(side_effect=AssertionError("unexpected child process"))
    monkeypatch.setattr("subprocess.Popen", spawn)
    result = CliRunner().invoke(main.app, ["run-status", "job1"])
    assert result.exit_code == 1, (result.exception, result.output)
    assert '"os_stage": "verifying"' in result.output
    assert '"worker": "completed"' in result.output and '"reported_verification": "pending"' in result.output
    assert "token" not in result.output and "local-only" not in result.output
    assert len(calls) == 1 and profile.client.is_closed
    spawn.assert_not_called()


def test_status_stdout_is_one_json_document(profile, monkeypatch):
    # Model a fresh CLI process. Pytest's handlers otherwise hide basicConfig output.
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", logging.WARNING)
    completed = dict(PENDING, stage="completed", verification=PASS)
    profile.client = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=completed))
    )
    monkeypatch.setattr(main, "MatrixClient", lambda config: profile)
    result = CliRunner().invoke(main.app, ["run-status", "job1"])
    assert result.exit_code == 0, (result.exception, result.output)
    assert json.loads(result.stdout) == project(completed, "job1")


@pytest.mark.parametrize("endpoint", ["", "http://os.invalid", "https://u@os.invalid", "https://os.invalid/?x=y"])
def test_endpoint_scope(profile, monkeypatch, endpoint):
    monkeypatch.setenv("MATRIX_OS_STATUS_URL", endpoint)
    with pytest.raises(ValueError):
        read_status(profile, "job1")


def test_no_ambient_token_or_path_input(profile, monkeypatch):
    with pytest.raises(ValueError):
        read_status(profile, "../job1")
    monkeypatch.delenv("MATRIX_OS_STATUS_TOKEN")
    with pytest.raises(ValueError):
        read_status(profile, "job1")


@pytest.mark.parametrize("status", [307, 401, 500, 200])
def test_one_attempt(profile, status):
    send = Mock(return_value=httpx.Response(status, content=b"x" * 66000, headers={"location": "https://else.invalid"}))
    profile.client = httpx.Client(transport=httpx.MockTransport(send), follow_redirects=True)
    with profile, pytest.raises(ValueError):
        read_status(profile, "job1")
    send.assert_called_once()


def test_unknowns_and_empty_proof():
    old = project({"schema_version": "1.0", "run_id": "job1", "status": "completed"}, "job1")
    assert old["os_stage"] == old["reported_verification"] == "unknown"
    other = project(dict(PENDING, stage="awaiting_sync", worker_status="bad\nvalue", verification={}), "job1")
    assert other["os_stage"] == "unknown(awaiting_sync)"
    assert other["worker"] == other["reported_verification"] == "unknown"
    assert project(dict(PENDING, verification=PASS), "job1")["reported_verification"] == "pass"
    bad = dict(PENDING, verification=dict(PASS, run_id="different"))
    assert project(bad, "job1")["reported_verification"] == "unknown"
    for mutation in ({"schema_version": "3.0"}, {"run_id": "another"}):
        with pytest.raises(ValueError):
            project(dict(PENDING, **mutation), "job1")


def test_entry_points_retained():
    toml = (Path(__file__).parents[2] / "pyproject.toml").read_text()
    for alias in ("matrix", "matrix-system"):
        assert f'{alias} = "matrix_system.cli.main:app"' in toml


@pytest.mark.skipif(not os.getenv("MATRIX_FIXTURES"), reason="requires paired review checkouts")
def test_matches_os_stages_and_decodes_actual_sdk_fixture():
    root = Path(os.environ["MATRIX_FIXTURES"])
    schema = json.loads((root / "os/contracts/run-envelope-v2.schema.json").read_text())
    assert STAGES == set(schema["properties"]["stage"]["enum"])
    fixture = json.loads((root / "sdk/tests/fixtures/hub-evidence.json").read_text())
    item = fixture["search"]["items"][0]
    data = dict(PENDING, catalog_item=item)
    result = project(data, "job1", release=True)
    assert result["catalog"]["status"] == "verified"
    assert result["reported_verification"] == "pending"
    item["version"] = "9.0.0"
    assert project(data, "job1", release=True)["catalog"]["status"] == "unknown"
