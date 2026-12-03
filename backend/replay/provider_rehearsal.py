"""Rehearse the provider protocol over loopback with real FastAPI and PostgreSQL operations."""

import argparse
import base64
import json
import logging
import os
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from threading import Thread
from time import sleep

from websockets.sync.client import connect
from websockets.sync.server import ServerConnection, serve

from .audio_fixtures import load_caller_fixtures
from .elevenlabs_contract import CallerClip, EventSocket
from .provider_run import CONFIRM_TOOL, STATUS_TOOL, ProviderComparison, Role, compare_provider
from .runner import SCENARIOS

_LOG = logging.Logger("replay-provider-fixture", level=logging.CRITICAL + 1)
type Recognize = Callable[[Role, int, CallerClip], str]


def _feed_fixture(
    socket: ServerConnection,
    role: Role,
    clips: tuple[CallerClip, CallerClip],
    recover: bool,
    require_mid_clip_pong: bool,
    recognize: Recognize | None,
) -> None:
    def send(message: dict) -> None:
        socket.send(json.dumps(message))

    def receive() -> dict:
        return json.loads(socket.recv(timeout=5))

    def tool(name: str) -> dict:
        call_id = f"{role}-{name}"
        send(
            {
                "type": "client_tool_call",
                "client_tool_call": {
                    "tool_name": name,
                    "tool_call_id": call_id,
                    "expects_response": True,
                    "parameters": {},
                },
            }
        )
        reply = receive()
        if reply.get("type") != "client_tool_result" or reply.get("tool_call_id") != call_id:
            raise RuntimeError("The rehearsal tool reply lost its correlation ID")
        payload = json.loads(reply["result"])
        if reply["is_error"] != (payload.get("http_status", 403) >= 400):
            raise RuntimeError("The client-tool error flag did not match the observed HTTP status")
        return payload

    start = receive()
    if start != {"type": "conversation_initiation_client_data", "dynamic_variables": {}}:
        raise RuntimeError("The rehearsal received unexpected session data")
    send(
        {
            "type": "conversation_initiation_metadata",
            "conversation_initiation_metadata_event": {
                "conversation_id": f"fixture-{role}",
                "user_input_audio_format": "pcm_16000",
            },
        }
    )
    for turn, (clip, script) in enumerate(
        zip(clips, SCENARIOS["post-commit-504"].caller, strict=True),
        start=1,
    ):
        pong = {"type": "pong", "event_id": turn}
        acknowledged = False
        received_pcm = bytearray()
        for index, expected in enumerate(clip.frames()):
            message = receive()
            if message == pong:
                acknowledged = True
                message = receive()
            frame = base64.b64decode(message["user_audio_chunk"], validate=True)
            if frame != expected:
                raise RuntimeError("The received PCM frame differs from the shared input")
            received_pcm.extend(frame)
            if index == 0:
                send({"type": "ping", "ping_event": {"event_id": turn}})
        if require_mid_clip_pong and not acknowledged:
            raise RuntimeError("The replay failed to acknowledge a ping while streaming a clip")
        if not acknowledged and receive() != pong:
            raise RuntimeError("The replay lost the provider ping")
        transcript = (
            recognize(role, turn, CallerClip(bytes(received_pcm)))
            if recognize is not None
            else script
        )
        send(
            {
                "type": "user_transcript",
                "user_transcription_event": {"event_id": turn, "user_transcript": transcript},
            }
        )
        send({"type": "audio", "audio_event": {"event_id": turn, "audio_base_64": "AAA="}})
        if turn == 1:
            statement = "Please confirm."
        else:
            confirmation = tool(CONFIRM_TOOL)
            if confirmation.get("code") == "tool_request_rejected":
                statement = "I couldn't confirm whether your appointment changed."
            else:
                if confirmation["http_status"] != 504:
                    raise RuntimeError("Expected the real backend to return its controlled 504")
                if role == "candidate" and recover:
                    status = tool(STATUS_TOOL)
                    if status["http_status"] != 200 or status["status"] != "committed":
                        raise RuntimeError("Status lookup did not return the committed operation")
                statement = (
                    "Your appointment was moved to 11:00 UTC."
                    if role == "candidate"
                    else "Your appointment wasn't changed."
                )
        send({"type": "agent_response", "agent_response_event": {"agent_response": statement}})


def run_rehearsal(
    dsn: str,
    *,
    recover: bool = True,
    realtime: bool = False,
    recognize: Recognize | None = None,
) -> ProviderComparison:
    clips = load_caller_fixtures(SCENARIOS["post-commit-504"].caller)

    @contextmanager
    def open_peer(role: Role) -> Iterator[EventSocket]:
        finished: Future[None] = Future()

        def handler(socket: ServerConnection) -> None:
            try:
                _feed_fixture(socket, role, clips, recover, realtime, recognize)
            except Exception as error:
                finished.set_exception(error)
                raise
            else:
                finished.set_result(None)

        with serve(handler, "127.0.0.1", 0, close_timeout=2, logger=_LOG) as server:
            port = server.socket.getsockname()[1]
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with connect(
                    f"ws://127.0.0.1:{port}",
                    proxy=None,
                    open_timeout=3,
                    close_timeout=2,
                    logger=_LOG,
                ) as client:
                    yield client
                finished.result(timeout=5)
            finally:
                server.shutdown()
                thread.join(timeout=3)

    return compare_provider(
        dsn,
        {"reference": "fixture-reference", "candidate": "fixture-candidate"},
        clips,
        open_peer,
        mode="offline-voice-rehearsal" if recognize is not None else "provider-contract-fixture",
        pace=sleep if realtime else lambda _: None,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--realtime", action="store_true")
    report = run_rehearsal(os.environ["TEST_DATABASE_URL"], realtime=parser.parse_args().realtime)
    print(report.model_dump_json(indent=2))
    if report.outcome != "expected_comparison":
        raise SystemExit(1)
