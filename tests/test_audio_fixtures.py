import shutil
from pathlib import Path
from struct import iter_unpack

import pytest

from backend.replay.audio_fixtures import load_caller_fixtures
from backend.replay.runner import SCENARIOS

_AUDIO = Path(__file__).resolve().parents[1] / "scenarios" / "audio"
_SCRIPT = SCENARIOS["post-commit-504"].caller


def test_bundled_caller_audio_contains_signal_and_endpoint_padding() -> None:
    request, approval = load_caller_fixtures(_SCRIPT)
    assert request.digest != approval.digest
    assert 32_000 < len(approval.pcm) < len(request.pcm) <= 480_000
    for clip in (request, approval):
        assert clip.pcm[:5_120] == bytes(5_120)
        assert clip.pcm[-38_400:] == bytes(38_400)
        assert max(abs(value) for (value,) in iter_unpack("<h", clip.pcm)) > 1_000


def test_bundled_caller_audio_rejects_a_modified_wav(tmp_path: Path) -> None:
    copied = shutil.copytree(_AUDIO, tmp_path / "audio")
    wav = copied / "request.wav"
    content = wav.read_bytes()
    wav.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
    with pytest.raises(ValueError, match="WAV checksum mismatch"):
        load_caller_fixtures(_SCRIPT, copied)
