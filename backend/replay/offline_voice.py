"""Verify streamed caller audio with a local recognizer and real transaction evidence."""

import argparse
import os
import subprocess
import wave
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic_ns
from typing import Literal

from pydantic import BaseModel

from .elevenlabs_contract import CallerClip
from .provider_rehearsal import run_rehearsal
from .provider_run import ProviderComparison, Role

_BASE_EN_SHA1 = "137c40403d78fd54d454da0f9bd998f78703390c"


class Recognition(BaseModel):
    role: Role
    turn: int
    received_pcm_sha256: str
    observed_transcript: str
    elapsed_ms: int


class OfflineVoiceEvidence(BaseModel):
    schema_version: Literal[1] = 1
    recognizer: Literal["whisper.cpp base.en"] = "whisper.cpp base.en"
    model_sha1: str = _BASE_EN_SHA1
    recognition: list[Recognition]
    comparison: ProviderComparison


def verify_model(model: Path) -> None:
    with model.open("rb") as file:
        observed = file_digest(file, "sha1").hexdigest()
    if observed != _BASE_EN_SHA1:
        raise ValueError("The model digest does not match the published whisper.cpp base.en model.")


def run_voice_rehearsal(dsn: str, model: Path, binary: str = "whisper-cli") -> OfflineVoiceEvidence:
    verify_model(model)
    recognition: list[Recognition] = []

    def recognize(role: Role, turn: int, clip: CallerClip) -> str:
        started = monotonic_ns()
        with TemporaryDirectory(prefix="replay-received-audio-") as directory:
            path = Path(directory) / "received.wav"
            prefix = path.with_suffix("")
            with wave.open(str(path), "wb") as file:
                file.setparams((1, 2, 16_000, 0, "NONE", "not compressed"))
                file.writeframes(clip.pcm)
            subprocess.run(
                [
                    binary,
                    "-m",
                    str(model),
                    "-f",
                    str(path),
                    "-l",
                    "en",
                    "-ng",
                    "-t",
                    "4",
                    "-nt",
                    "-otxt",
                    "-of",
                    str(prefix),
                ],
                check=True,
                timeout=15,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            text = prefix.with_suffix(".txt").read_text(encoding="utf-8").strip()
        recognition.append(
            Recognition(
                role=role,
                turn=turn,
                received_pcm_sha256=clip.digest,
                observed_transcript=text,
                elapsed_ms=(monotonic_ns() - started) // 1_000_000,
            )
        )
        return text

    comparison = run_rehearsal(dsn, realtime=True, recognize=recognize)
    return OfflineVoiceEvidence(recognition=recognition, comparison=comparison)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--binary", default="whisper-cli")
    args = parser.parse_args()
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        parser.error("Set the disposable TEST_DATABASE_URL or use make voice-rehearsal.")
    try:
        report = run_voice_rehearsal(dsn, args.model, args.binary)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    print(report.model_dump_json(indent=2))
    if report.comparison.outcome != "expected_comparison":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
