"""Generate the shared synthetic caller input and its integrity manifest."""

import argparse
import json
import subprocess
import sys
import wave
from array import array
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

_RATE = 16_000
_PAD_BEFORE_MS = 160
_PAD_AFTER_MS = 1_200
_SCENARIO = "post-commit-504"
_NAMES = ("request.wav", "approval.wav")
_ECOSYSTEM = "1.51+dfsg-10+deb12u2"
_VOICE = "en-us"
_SPEED = 145


def _convert_pcm(raw: bytes, source_rate: int) -> bytes:
    source = array("h")
    source.frombytes(raw)
    if sys.byteorder == "big":
        source.byteswap()
    if not source or max(map(abs, source)) == 0:
        raise ValueError("The synthesizer produced no spoken audio")
    result = array("h")
    for frame in range(len(source) * _RATE // source_rate):
        index, fraction = divmod(frame * source_rate, _RATE)
        next_value = source[min(index + 1, len(source) - 1)]
        result.append((source[index] * (_RATE - fraction) + next_value * fraction) // _RATE)
    if sys.byteorder == "big":
        result.byteswap()
    return (
        bytes(_PAD_BEFORE_MS * _RATE // 1_000 * 2)
        + result.tobytes()
        + bytes(_PAD_AFTER_MS * _RATE // 1_000 * 2)
    )


def _synthesize(script: str, output: Path, raw_path: Path) -> dict[str, str | int]:
    spoken = script.replace("SVC-1042", "S V C one zero four two").replace("UTC", "U T C")
    subprocess.run(
        ["espeak-ng", "-v", _VOICE, "-s", str(_SPEED), "-w", str(raw_path), "--", spoken],
        check=True,
    )
    with wave.open(str(raw_path), "rb") as recorded:
        if recorded.getnchannels() != 1 or recorded.getsampwidth() != 2:
            raise ValueError("Unexpected synthesizer output format")
        pcm = _convert_pcm(recorded.readframes(recorded.getnframes()), recorded.getframerate())
    samples = len(pcm) // 2
    if samples > 15 * _RATE:
        raise ValueError("The clip exceeds the 15 second replay limit")
    with wave.open(str(output), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(_RATE)
        file.writeframes(pcm)
    return {
        "filename": output.name,
        "script": script,
        "frames": samples,
        "duration_ms": round(samples * 1_000 / _RATE),
        "wav_sha256": sha256(output.read_bytes()).hexdigest(),
        "pcm_sha256": sha256(pcm).hexdigest(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    script = json.loads(args.fixtures.read_text(encoding="utf-8"))[_SCENARIO]["caller"]
    args.output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as temporary:
        raw_path = Path(temporary) / "raw.wav"
        clips = [
            _synthesize(text, args.output / name, raw_path)
            for name, text in zip(_NAMES, script, strict=True)
        ]
    manifest = {
        "schema_version": 1,
        "scenario": _SCENARIO,
        "synthesis": {
            "engine": "eSpeak NG",
            "debian_package": _ECOSYSTEM,
            "voice": _VOICE,
            "words_per_minute": _SPEED,
            "padding_before_ms": _PAD_BEFORE_MS,
            "padding_after_ms": _PAD_AFTER_MS,
        },
        "format": {"channels": 1, "sample_width_bytes": 2, "sample_rate_hz": _RATE},
        "clips": clips,
    }
    (args.output / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
