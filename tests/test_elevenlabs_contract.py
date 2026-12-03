import base64
import json
import wave
from collections import deque
from pathlib import Path

import pytest

from backend.replay import elevenlabs_contract
from backend.replay.elevenlabs_contract import CallerClip, replay_contract


class FixtureSocket:
    def __init__(self, events: list[dict]) -> None:
        self.pending = deque(events)
        self.sent: list[dict] = []
        self.trace: list[str] = []

    def send(self, message: str) -> None:
        payload = json.loads(message)
        self.sent.append(payload)
        self.trace.append("clip" if "user_audio_chunk" in payload else payload["type"])

    def recv(self, *, timeout: float) -> str:
        if timeout == 0 or not self.pending:
            raise TimeoutError("fixture event missing")
        event = self.pending.popleft()
        self.trace.append(event["type"])
        return json.dumps(event)


def metadata(fmt: str = "pcm_16000") -> dict:
    return {
        "type": "conversation_initiation_metadata",
        "conversation_initiation_metadata_event": {
            "conversation_id": "conv_fixture",
            "user_input_audio_format": fmt,
            "agent_output_audio_format": "pcm_24000",
        },
    }


def _reply(text: str) -> dict:
    return {"type": "agent_response", "agent_response_event": {"agent_response": text}}


def test_same_input_sent_to_two_configurations_and_gated_on_agent_reply() -> None:
    def socket(statement: str) -> FixtureSocket:
        return FixtureSocket(
            [
                metadata(),
                {"type": "ping", "ping_event": {"event_id": 7}},
                _reply("Hello"),
                {"type": "user_transcript"},
                _reply("Please confirm."),
                {"type": "audio"},
                {"type": "user_transcript"},
                {
                    "type": "agent_tool_response",
                    "agent_tool_response": {"tool_name": "confirm_booking", "is_error": True},
                },
                _reply(statement),
            ]
        )

    reference = socket("Your appointment wasn't changed.")
    candidate = socket("Your appointment was moved.")
    clips = (CallerClip(b"\x00\x01" * 640), CallerClip(b"\x00\x02" * 640))
    reports = [
        replay_contract(transport, name, clips, {"run_id": name}, pace=lambda _: None)
        for name, transport in (("reference", reference), ("candidate", candidate))
    ]
    assert reports[0].input_sha256 == reports[1].input_sha256
    assert all(report.sent_pcm_sha256 == report.input_sha256 for report in reports)
    assert all(report.complete for report in reports)
    assert reports[0].transcript == ("Please confirm.", "Your appointment wasn't changed.")
    assert reports[1].audio_events_received == 1
    assert reports[1].tool_results == (("confirm_booking", True),)
    expected = [clip.pcm for clip in clips]
    for transport in (reference, candidate):
        actual = [
            base64.b64decode(frame["user_audio_chunk"])
            for frame in transport.sent
            if "user_audio_chunk" in frame
        ]
        assert actual == expected
        assert transport.trace.index("user_transcript") < transport.trace.index("clip", 3)
        assert {"type": "pong", "event_id": 7} in transport.sent


def test_missing_events_are_incomplete_and_audio_must_match_format(tmp_path: Path) -> None:
    path = tmp_path / "synthetic.wav"
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        file.writeframes(b"\x00\x01" * 641)
    clip = CallerClip.from_wave(path)
    assert list(map(len, clip.frames())) == [1280, 2]
    timed_out = replay_contract(
        FixtureSocket([metadata()]), "reference", (clip, clip), {}, pace=lambda _: None
    )
    assert not timed_out.complete
    assert timed_out.transcript == ()
    assert timed_out.sent_pcm_sha256 == (clip.digest,)
    with pytest.raises(ValueError, match="negotiate"):
        replay_contract(FixtureSocket([metadata("ulaw_8000")]), "reference", (clip, clip), {})
    with pytest.raises(ValueError, match="nonempty"):
        CallerClip(b"")


def test_caller_clips_wait_for_greeting_and_confirmation_audio(monkeypatch) -> None:
    now = 0.0
    clip_starts: list[float] = []

    def advance(seconds: float) -> None:
        nonlocal now
        now += seconds

    def audio(milliseconds: int) -> dict:
        encoded = base64.b64encode(bytes(48 * milliseconds)).decode("ascii")
        return {"type": "audio", "audio_event": {"audio_base_64": encoded}}

    events = deque(
        [
            (0.0, metadata()),
            (0.1, audio(800)),
            (0.3, _reply("Hello")),
            (0.6, audio(500)),
            (0.7, {"type": "ping", "ping_event": {"event_id": 7}}),
            (1.9, {"type": "user_transcript"}),
            (2.0, audio(1000)),
            (2.1, _reply("Please confirm.")),
            (3.6, {"type": "user_transcript"}),
            (3.7, audio(500)),
            (3.8, _reply("Your appointment was moved.")),
        ]
    )

    class TimedSocket(FixtureSocket):
        def send(self, message: str) -> None:
            super().send(message)
            if "user_audio_chunk" in self.sent[-1]:
                clip_starts.append(now)

        def recv(self, *, timeout: float) -> str:
            nonlocal now
            if not events or events[0][0] > now + timeout:
                advance(timeout)
                raise TimeoutError
            timestamp, event = events.popleft()
            now = max(timestamp, now)
            return json.dumps(event)

    monkeypatch.setattr(elevenlabs_contract, "monotonic", lambda: now)
    clip = CallerClip(b"\x00\x01" * 640)
    result = replay_contract(
        TimedSocket([]), "reference", (clip, clip), {}, pace=advance, respect_agent_playback=True
    )

    assert clip_starts == pytest.approx([1.75, 3.35])
    assert now == pytest.approx(4.55)
    assert result.transcript == ("Please confirm.", "Your appointment was moved.")
    assert result.sent_pcm_sha256 == (clip.digest, clip.digest)
    assert result.complete and result.pongs_sent == 1


def test_truncated_wav_fails_instead_of_sending_incomplete_audio(tmp_path: Path) -> None:
    path = tmp_path / "synthetic.wav"
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        file.writeframes(b"\x00\x01" * 640)
    with pytest.raises(ValueError, match="incomplete PCM"):
        CallerClip.from_wave_bytes(path.read_bytes()[:-2])


def _correction(original: str, corrected: object) -> dict:
    return {
        "type": "agent_response_correction",
        "agent_response_correction_event": {
            "original_agent_response": original,
            "corrected_agent_response": corrected,
            "event_id": 9,
            "response_id": "response_fixture",
        },
    }


def test_interrupted_response_is_replaced_by_the_text_the_caller_heard() -> None:
    clip = CallerClip(b"\x00\x01" * 640)
    result = replay_contract(
        FixtureSocket(
            [
                metadata(),
                _reply("Hello"),
                _correction("Hello", "Hel"),
                {"type": "user_transcript"},
                _reply("Please confirm the change."),
                {"type": "user_transcript"},
                _correction("Please confirm the change.", "Please confirm"),
                _reply("Your appointment was moved to 11:00 UTC."),
            ]
        ),
        "candidate",
        (clip, clip),
        {},
        pace=lambda _: None,
    )
    # The greeting is not part of the evaluated transcript, so its correction changes nothing.
    assert result.complete
    assert result.transcript == ("Please confirm", "Your appointment was moved to 11:00 UTC.")


def test_correction_after_the_final_response_replaces_the_final_statement(monkeypatch) -> None:
    now = 0.0
    final = "Your appointment was moved to 11:00 UTC."
    events = deque(
        [
            (0.0, metadata()),
            (0.1, _reply("Hello")),
            (1.0, {"type": "user_transcript"}),
            (1.1, _reply("Please confirm.")),
            (2.2, {"type": "user_transcript"}),
            (2.3, _reply(final)),
            (2.5, _correction(final, "Your appointment was moved to")),
        ]
    )

    def advance(seconds: float) -> None:
        nonlocal now
        now += seconds

    class TimedSocket(FixtureSocket):
        def recv(self, *, timeout: float) -> str:
            nonlocal now
            if not events or events[0][0] > now + timeout:
                advance(timeout)
                raise TimeoutError
            timestamp, event = events.popleft()
            now = max(timestamp, now)
            return json.dumps(event)

    monkeypatch.setattr(elevenlabs_contract, "monotonic", lambda: now)
    clip = CallerClip(b"\x00\x01" * 640)
    result = replay_contract(
        TimedSocket([]), "candidate", (clip, clip), {}, pace=advance, respect_agent_playback=True
    )

    assert result.complete
    assert result.transcript == ("Please confirm.", "Your appointment was moved to")
    assert not events


def test_malformed_correction_is_rejected() -> None:
    clip = CallerClip(b"\x00\x01" * 640)
    socket = FixtureSocket([metadata(), _correction("Hello", None)])
    with pytest.raises(ValueError, match="correction"):
        replay_contract(socket, "candidate", (clip, clip), {}, pace=lambda _: None)
