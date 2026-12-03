"""Check local T09 prerequisites and retain the evidence from an explicitly started live run."""

import argparse
import json
import os
import re
import stat
import subprocess
import sys
import wave
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryFile
from uuid import uuid4

from .audio_fixtures import load_caller_fixtures

KEY = "ELEVENLABS_API_KEY"
REFERENCE = "REPLAY_ELEVENLABS_REFERENCE_AGENT_ID"
CANDIDATE = "REPLAY_ELEVENLABS_CANDIDATE_AGENT_ID"
REFERENCE_VERSION = "REPLAY_ELEVENLABS_REFERENCE_VERSION_ID"
CANDIDATE_VERSION = "REPLAY_ELEVENLABS_CANDIDATE_VERSION_ID"
_ROOT = Path(__file__).resolve().parents[2]
_MAX_REPORT_BYTES = 1_048_576


def valid_agent_id(value: str) -> bool:
    return re.fullmatch(r"agent_[a-zA-Z0-9]+", value) is not None


def configured_versions(env: Mapping[str, str]) -> dict[str, str]:
    versions = {
        "reference": env.get(REFERENCE_VERSION, ""),
        "candidate": env.get(CANDIDATE_VERSION, ""),
    }
    if not any(versions.values()):
        return {}
    if len(set(versions.values())) != 2 or not all(
        re.fullmatch(r"agtvrsn_[a-zA-Z0-9]+", value) for value in versions.values()
    ):
        raise ValueError("Provide two distinct agtvrsn_ IDs in the version environment variables.")
    return versions


def credential_checks(env: Mapping[str, str]) -> dict[str, bool]:
    key = env.get(KEY, "")
    reference = env.get(REFERENCE, "")
    candidate = env.get(CANDIDATE, "")
    try:
        configured_versions(env)
    except ValueError:
        valid_versions = False
    else:
        valid_versions = True
    return {
        KEY: bool(key) and len(key) <= 512 and not any(character.isspace() for character in key),
        REFERENCE: valid_agent_id(reference),
        CANDIDATE: valid_agent_id(candidate),
        "distinct_test_agents": bool(reference and candidate and reference != candidate),
        "version_selection_valid": valid_versions,
    }


def _docker_ready() -> bool:
    try:
        for command in (["docker", "compose", "version"], ["docker", "info"]):
            subprocess.run(
                command,
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
            )
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def _bundled_pcm_digests(root: Path) -> tuple[str, str]:
    scenario = json.loads((root / "scenarios" / "fixtures.json").read_text(encoding="utf-8"))
    request, approval = load_caller_fixtures(
        scenario["post-commit-504"]["caller"], root / "scenarios" / "audio"
    )
    return request.digest, approval.digest


def preflight(root: Path, env: Mapping[str, str], *, docker_ready: bool) -> dict:
    checks = credential_checks(env)
    checks["docker"] = docker_ready
    try:
        digests = _bundled_pcm_digests(root)
    except (OSError, ValueError, KeyError, TypeError, wave.Error, EOFError):
        digests = None
    checks["bundled_wav_pair"] = digests is not None
    return {
        "mode": "t09-preflight",
        "ready": all(checks.values()),
        "checks": checks,
        "input_pcm_sha256": digests,
    }


def _private_directory(destination: Path) -> None:
    destination.mkdir(mode=0o700, exist_ok=True)
    attributes = destination.lstat()
    if (
        not stat.S_ISDIR(attributes.st_mode)
        or attributes.st_mode & 0o077
        or attributes.st_uid != os.geteuid()
    ):
        raise ValueError("Use a private evidence directory owned by the operator")
    if not os.access(destination, os.W_OK):
        raise ValueError("The private evidence directory is not writable")


def save_live_receipt(
    payload: bytes,
    exit_status: int,
    expected_pcm: tuple[str, str],
    destination: Path,
) -> Path:
    if not payload or len(payload) > _MAX_REPORT_BYTES:
        raise ValueError("The live runner did not produce a bounded evidence report")
    report = json.loads(payload)
    if not isinstance(report, dict) or report.get("mode") != "elevenlabs-live":
        raise ValueError("Only a live provider receipt can be saved here")
    if report.get("schema_version") != 1 or report.get("route") != "elevenlabs-client-tools":
        raise ValueError("Unexpected live receipt format")
    if report.get("input_pcm_sha256") != list(expected_pcm):
        raise ValueError("The receipt does not identify the preflight WAV inputs")
    outcome = report.get("outcome")
    valid_status = {"expected_comparison": 0, "inconclusive": 1, "unexpected_behavior": 1}
    if not isinstance(outcome, str) or valid_status.get(outcome) != exit_status:
        raise ValueError("The receipt and runner exit status disagree")
    if not all(isinstance(report.get(side), dict) for side in ("reference", "candidate")):
        raise ValueError("The receipt is missing one of its two runs")

    _private_directory(destination)
    day = datetime.now(UTC).strftime("%Y-%m-%d_%H-%M-%SZ")
    path = destination / f"t09-{day}-{uuid4().hex[:8]}.json"
    with NamedTemporaryFile(dir=destination, delete=False) as staging:
        temporary = Path(staging.name)
        try:
            staging.write(payload)
            staging.flush()
            os.fsync(staging.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "check-connection", "live"))
    args = parser.parse_args()
    if args.action == "check-connection":
        checks = credential_checks(os.environ)
        checks["docker"] = _docker_ready()
        if not all(checks.values()):
            print(json.dumps({"mode": "t09-check-connection", "ready": False, "checks": checks}))
            raise SystemExit(2)
        reference, candidate = os.environ[REFERENCE], os.environ[CANDIDATE]
        process = subprocess.run(
            ["sh", "scripts/test", "--provider-check", reference, candidate],
            cwd=_ROOT,
            check=False,
        )
        raise SystemExit(process.returncode)

    checked = preflight(_ROOT, os.environ, docker_ready=_docker_ready())
    if args.action == "preflight" or not checked["ready"]:
        print(json.dumps(checked, indent=2))
        raise SystemExit(0 if checked["ready"] else 2)

    destination = _ROOT / "private-results"
    try:
        _private_directory(destination)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    with TemporaryFile() as output:
        process = subprocess.run(
            ["sh", "scripts/test", "--provider-live", os.environ[REFERENCE], os.environ[CANDIDATE]],
            cwd=_ROOT,
            stdout=output,
            check=False,
        )
        output.seek(0)
        try:
            saved = save_live_receipt(
                output.read(_MAX_REPORT_BYTES + 1),
                process.returncode,
                checked["input_pcm_sha256"],
                destination,
            )
        except (OSError, ValueError) as error:
            print(f"T09 report was not saved: {error}", file=sys.stderr)
            raise SystemExit(process.returncode or 2) from None
    print(f"Recorded T09 evidence at {saved.relative_to(_ROOT)}")
    raise SystemExit(process.returncode)


if __name__ == "__main__":
    main()
