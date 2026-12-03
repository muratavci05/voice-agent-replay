import json
import sys
from pathlib import Path

import pytest

from backend.replay import t09
from backend.replay.t09 import (
    CANDIDATE,
    CANDIDATE_VERSION,
    KEY,
    REFERENCE,
    REFERENCE_VERSION,
    preflight,
    save_live_receipt,
)

_PROJECT = Path(__file__).resolve().parents[1]
_INPUT = ("a" * 64, "b" * 64)


def _receipt(**changes: object) -> bytes:
    report = {
        "schema_version": 1,
        "route": "elevenlabs-client-tools",
        "mode": "elevenlabs-live",
        "outcome": "inconclusive",
        "input_pcm_sha256": _INPUT,
        "reference": {},
        "candidate": {},
    }
    return json.dumps(report | changes).encode()


def test_preflight_identifies_missing_access_without_revealing_credentials() -> None:
    checked = preflight(_PROJECT, {}, docker_ready=True)
    assert not checked["ready"]
    assert checked["checks"]["bundled_wav_pair"]
    assert [checked["checks"][name] for name in (KEY, REFERENCE, CANDIDATE)] == [False] * 3
    environment = {
        KEY: "sensitive-fixture-key",
        REFERENCE: "agent_reference1",
        CANDIDATE: "agent_candidate2",
    }
    checked = preflight(_PROJECT, environment, docker_ready=True)
    assert checked["ready"]
    assert all(value not in json.dumps(checked) for value in environment.values())
    duplicate = preflight(
        _PROJECT,
        environment | {CANDIDATE: environment[REFERENCE]},
        docker_ready=True,
    )
    assert not duplicate["ready"]
    assert not duplicate["checks"]["distinct_test_agents"]


def test_inconclusive_live_receipt_is_preserved_in_a_private_file(tmp_path: Path) -> None:
    folder = tmp_path / "private"
    saved = save_live_receipt(_receipt(), 1, _INPUT, folder)
    assert saved.is_file()
    assert json.loads(saved.read_bytes())["outcome"] == "inconclusive"
    assert folder.stat().st_mode & 0o777 == 0o700
    assert saved.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    ("reference", "candidate", "valid"),
    [
        ("", "", True),
        ("agtvrsn_ref123", "agtvrsn_cand123", True),
        ("agtvrsn_ref123", "", False),
        ("agtbrch_ref123", "agtvrsn_cand123", False),
        ("agtvrsn_ref123", "agtvrsn_ref123", False),
    ],
)
def test_preflight_validates_the_optional_version_pair(
    reference: str, candidate: str, valid: bool
) -> None:
    environment = {
        KEY: "sensitive-fixture-key",
        REFERENCE: "agent_reference1",
        CANDIDATE: "agent_candidate2",
        REFERENCE_VERSION: reference,
        CANDIDATE_VERSION: candidate,
    }
    checked = preflight(_PROJECT, environment, docker_ready=True)
    assert checked["ready"] is valid
    assert checked["checks"]["version_selection_valid"] is valid
    assert "agtvrsn_" not in json.dumps(checked)


def test_missing_access_blocks_live_runner_before_it_can_start(monkeypatch, capsys) -> None:
    for name in (KEY, REFERENCE, CANDIDATE):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "argv", ["t09", "live"])
    monkeypatch.setattr(t09, "_docker_ready", lambda: True)
    monkeypatch.setattr(t09.subprocess, "run", lambda *_, **__: pytest.fail("Live runner started"))
    with pytest.raises(SystemExit) as stopped:
        t09.main()
    assert stopped.value.code == 2
    assert not json.loads(capsys.readouterr().out)["ready"]


def test_live_receipt_cannot_be_written_to_a_shared_directory(tmp_path: Path) -> None:
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o755)
    with pytest.raises(ValueError, match="private evidence directory"):
        save_live_receipt(_receipt(), 1, _INPUT, folder)
    assert not list(folder.iterdir())


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        (_receipt(mode="offline-voice-rehearsal"), 1),
        (_receipt(input_pcm_sha256=["unexpected"]), 1),
        (_receipt(), 0),
        (_receipt(candidate=None), 1),
    ],
)
def test_preflight_or_invalid_results_cannot_be_saved_as_live(
    tmp_path: Path,
    payload: bytes,
    status: int,
) -> None:
    folder = tmp_path / "private"
    with pytest.raises(ValueError):
        save_live_receipt(payload, status, _INPUT, folder)
    assert not folder.exists()
