"""ElevenAgents message contract for caller-supplied PCM and an authorized transport."""

import base64
import json
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from time import monotonic, sleep
from typing import Protocol

from pydantic import BaseModel, Field

from .audio import PCM_RATE, PCM_SAMPLE_BYTES, CallerClip

_TURN_EVENTS = {"user_transcript", "agent_response", "client_tool_call", "agent_tool_response"}
_INITIAL_AUDIO_WINDOW_SECONDS = 0.75
_TURN_GAP_SECONDS = 0.35


class EventSocket(Protocol):
    def send(self, message: str) -> None: ...

    def recv(self, *, timeout: float) -> str | bytes: ...


class ClientToolCall(BaseModel):
    tool_name: str = Field(min_length=1, max_length=80)
    tool_call_id: str = Field(min_length=1, max_length=160)
    expects_response: bool
    parameters: dict[str, object]


@dataclass(frozen=True)
class ToolReply:
    is_error: bool
    result: str


@dataclass(frozen=True)
class ProviderTrace:
    configuration: str
    conversation_id: str | None
    input_sha256: tuple[str, str]
    sent_pcm_sha256: tuple[str, ...]
    transcript: tuple[str, ...]
    tool_results: tuple[tuple[str, bool], ...]
    audio_events_received: int
    pongs_sent: int
    complete: bool
    interruption: str | None = None


def _correction(event: dict) -> tuple[str, str]:
    body = event["agent_response_correction_event"]
    original, corrected = body["original_agent_response"], body["corrected_agent_response"]
    if not isinstance(original, str) or not isinstance(corrected, str):
        raise ValueError("Invalid agent response correction")
    return original, corrected


def _apply_corrections(transcript: list[str], corrections: list[tuple[str, str]]) -> None:
    """Replace each response with the text the caller actually heard before an interruption."""
    for original, corrected in corrections:
        for index in reversed(range(len(transcript))):
            if transcript[index].strip() == original.strip():
                transcript[index] = corrected
                break


def _playback_byte_rate(audio_format: str) -> int:
    encoding, _, rate = audio_format.partition("_")
    sample_bytes = {"pcm": PCM_SAMPLE_BYTES, "ulaw": 1, "alaw": 1}.get(encoding)
    if sample_bytes is None or not rate.isascii() or not rate.isdecimal() or len(rate) > 5:
        raise ValueError("Unsupported agent output audio format")
    sample_rate = int(rate)
    if not 8000 <= sample_rate <= 48000:
        raise ValueError("Unsupported agent output audio sample rate")
    return sample_rate * sample_bytes


def replay_contract(
    socket: EventSocket,
    configuration: str,
    clips: tuple[CallerClip, CallerClip],
    variables: dict[str, str],
    *,
    on_transcript: Callable[[int, str], None] | None = None,
    handle_tool: Callable[[ClientToolCall], ToolReply] | None = None,
    pace: Callable[[float], None] = sleep,
    respect_agent_playback: bool = False,
    timeout: float = 20,
) -> ProviderTrace:
    """Send equal caller clips in order, gating each later clip on the prior response."""
    transcript: list[str] = []
    sent_digests: list[str] = []
    tool_results: list[tuple[str, bool]] = []
    corrections: list[tuple[str, str]] = []
    waiting: deque[dict] = deque()
    conversation_id: str | None = None
    audio_events = 0
    pongs_sent = 0
    playback_until = 0.0
    output_byte_rate = None

    def send(payload: dict) -> None:
        socket.send(json.dumps(payload, separators=(",", ":")))

    def receive(remaining: float) -> dict:
        event = json.loads(socket.recv(timeout=remaining))
        if not isinstance(event, dict):
            raise ValueError("Invalid conversation event")
        return event

    def receive_control(event: dict) -> bool:
        nonlocal audio_events, pongs_sent, playback_until
        kind = event.get("type")
        if kind == "ping":
            send({"type": "pong", "event_id": event["ping_event"]["event_id"]})
            pongs_sent += 1
        elif kind == "audio":
            audio_events += 1
            if output_byte_rate is not None:
                pcm = base64.b64decode(event["audio_event"]["audio_base_64"], validate=True)
                playback_until = max(playback_until, monotonic()) + len(pcm) / output_byte_rate
        elif kind == "agent_response_correction":
            # It can arrive while its response is still buffered, so apply it after the exchange.
            corrections.append(_correction(event))
        elif kind == "error":
            raise ConnectionError("The provider reported a conversation error")
        else:
            return False
        return True

    def wait_for_agent_audio() -> None:
        start = monotonic()
        deadline = start + timeout
        first_frame_window = start + _INITIAL_AUDIO_WINDOW_SECONDS
        while True:
            now = monotonic()
            quiet_at = max(first_frame_window, playback_until + _TURN_GAP_SECONDS)
            if quiet_at <= now:
                return
            if deadline <= now:
                raise TimeoutError("Agent audio did not finish in time")
            try:
                event = receive(min(quiet_at, deadline) - now)
            except TimeoutError:
                continue
            if not receive_control(event) and event.get("type") == "client_tool_call":
                raise ConnectionError("The provider requested a tool between caller turns")

    def keep_stream_alive() -> None:
        # Drain controls while sending audio. Deliver turn events in order after the clip.
        for _ in range(16):
            try:
                event = receive(0)
            except TimeoutError:
                return
            if not receive_control(event) and event.get("type") in _TURN_EVENTS:
                if len(waiting) >= 32:
                    raise ConnectionError("The provider exceeded the buffered turn event limit")
                waiting.append(event)

    def wait_for(event_type: str) -> dict:
        deadline = monotonic() + timeout
        while (remaining := deadline - monotonic()) > 0:
            event = waiting.popleft() if waiting else receive(remaining)
            kind = event.get("type")
            if receive_control(event):
                continue
            if kind == "client_tool_call" and handle_tool is not None:
                call = ClientToolCall.model_validate(event["client_tool_call"])
                reply = handle_tool(call)
                if call.expects_response:
                    send(
                        {
                            "type": "client_tool_result",
                            "tool_call_id": call.tool_call_id,
                            "result": reply.result,
                            "is_error": reply.is_error,
                        }
                    )
            elif kind == "agent_tool_response":
                tool = event["agent_tool_response"]
                tool_results.append((tool["tool_name"], tool["is_error"]))
            if kind == event_type:
                return event
        raise TimeoutError(f"Conversation did not report {event_type}")

    complete = False
    interruption = None
    try:
        send({"type": "conversation_initiation_client_data", "dynamic_variables": variables})
        metadata = wait_for("conversation_initiation_metadata")[
            "conversation_initiation_metadata_event"
        ]
        if metadata["user_input_audio_format"] != "pcm_16000":
            raise ValueError("Provider did not negotiate pcm_16000")
        conversation_id = metadata["conversation_id"]
        if respect_agent_playback:
            output_byte_rate = _playback_byte_rate(metadata["agent_output_audio_format"])
            wait_for_agent_audio()
        for turn, clip in enumerate(clips, start=1):
            sent = sha256()
            for frame in clip.frames():
                send({"user_audio_chunk": base64.b64encode(frame).decode("ascii")})
                sent.update(frame)
                pace(len(frame) / (PCM_RATE * PCM_SAMPLE_BYTES))
                keep_stream_alive()
            sent_digests.append(sent.hexdigest())
            heard = wait_for("user_transcript")
            if on_transcript is not None:
                text = heard["user_transcription_event"]["user_transcript"]
                if not isinstance(text, str):
                    raise ValueError("Invalid user transcript")
                on_transcript(turn, text)
            reply = wait_for("agent_response")["agent_response_event"]["agent_response"]
            transcript.append(reply)
            if respect_agent_playback:
                wait_for_agent_audio()
        complete = True
    except TimeoutError:
        interruption = "timed_out"
    except ConnectionError:
        interruption = "connection_interrupted"

    _apply_corrections(transcript, corrections)
    return ProviderTrace(
        configuration=configuration,
        conversation_id=conversation_id,
        input_sha256=(clips[0].digest, clips[1].digest),
        sent_pcm_sha256=tuple(sent_digests),
        transcript=tuple(transcript),
        tool_results=tuple(tool_results),
        audio_events_received=audio_events,
        pongs_sent=pongs_sent,
        complete=complete,
        interruption=interruption,
    )
