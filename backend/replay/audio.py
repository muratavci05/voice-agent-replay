import wave
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Self

PCM_RATE = 16_000
PCM_SAMPLE_BYTES = 2
_FRAME_BYTES = 640 * PCM_SAMPLE_BYTES
_MAX_CLIP_BYTES = 15 * PCM_RATE * PCM_SAMPLE_BYTES


@dataclass(frozen=True)
class CallerClip:
    pcm: bytes

    def __post_init__(self) -> None:
        if not 0 < len(self.pcm) <= _MAX_CLIP_BYTES or len(self.pcm) % PCM_SAMPLE_BYTES:
            raise ValueError("Provide up to 15 seconds of nonempty PCM16 audio per clip")

    @classmethod
    def from_wave(cls, path: Path) -> Self:
        with wave.open(str(path), "rb") as source:
            return cls._from_recording(source)

    @classmethod
    def from_wave_bytes(cls, data: bytes) -> Self:
        with wave.open(BytesIO(data), "rb") as source:
            return cls._from_recording(source)

    @classmethod
    def _from_recording(cls, source: wave.Wave_read) -> Self:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (
            1,
            PCM_SAMPLE_BYTES,
            PCM_RATE,
        ):
            raise ValueError("Replay input must be mono 16 kHz PCM16 WAV")
        frames = source.getnframes()
        if not 0 < frames <= _MAX_CLIP_BYTES // PCM_SAMPLE_BYTES:
            raise ValueError("Provide up to 15 seconds of nonempty PCM16 audio per clip")
        pcm = source.readframes(frames)
        if len(pcm) != frames * PCM_SAMPLE_BYTES:
            raise ValueError("The WAV contains an incomplete PCM payload")
        return cls(pcm)

    @property
    def digest(self) -> str:
        return sha256(self.pcm).hexdigest()

    def frames(self) -> Iterator[bytes]:
        for offset in range(0, len(self.pcm), _FRAME_BYTES):
            yield self.pcm[offset : offset + _FRAME_BYTES]
