import json
from hashlib import sha256
from pathlib import Path

from .audio import CallerClip

_AUDIO = Path(__file__).resolve().parents[2] / "scenarios" / "audio"
_NAMES = ("request.wav", "approval.wav")


def load_caller_fixtures(
    expected_script: list[str], audio: Path = _AUDIO
) -> tuple[CallerClip, CallerClip]:
    manifest = json.loads((audio / "manifest.json").read_text(encoding="utf-8"))
    if manifest["schema_version"] != 1 or manifest["scenario"] != "post-commit-504":
        raise ValueError("Unexpected caller fixture manifest")
    clips: list[CallerClip] = []
    for filename, script, entry in zip(_NAMES, expected_script, manifest["clips"], strict=True):
        if entry["filename"] != filename or entry["script"] != script:
            raise ValueError("The caller fixture differs from the accepted scenario")
        raw = (audio / filename).read_bytes()
        if sha256(raw).hexdigest() != entry["wav_sha256"]:
            raise ValueError(f"WAV checksum mismatch for {filename}")
        clip = CallerClip.from_wave_bytes(raw)
        if clip.digest != entry["pcm_sha256"] or len(clip.pcm) // 2 != entry["frames"]:
            raise ValueError(f"PCM checksum or frame count mismatch for {filename}")
        clips.append(clip)
    return clips[0], clips[1]
