import argparse
import json
import logging
import os
import socket
import ssl
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import httpx2
from websockets.exceptions import InvalidStatus, WebSocketException
from websockets.sync.client import connect

from .elevenlabs_contract import EventSocket
from .t09 import configured_versions, valid_agent_id

_HOST = "api.elevenlabs.io"
_SOCKET_PATH = "/v1/convai/conversation"
_SIGN_URL = f"https://{_HOST}{_SOCKET_PATH}/get-signed-url"
_QUIET = logging.Logger("replay-elevenlabs", level=logging.CRITICAL + 1)


class InvalidSignedUrl(ValueError):
    """The provider reply could not be used as a trusted WebSocket URL."""


class SigningRejected(httpx2.HTTPStatusError):
    def __init__(self, response: httpx2.Response, detail: str):
        super().__init__(detail, request=response.request, response=response)
        self.detail = detail


def _read_signing_body(response: httpx2.Response) -> bytearray:
    document = bytearray()
    for chunk in response.iter_bytes(chunk_size=4096):
        document.extend(chunk)
        if len(document) > 16_384:
            raise InvalidSignedUrl("Invalid signed URL response")
    return document


def _signing_rejection(response: httpx2.Response) -> str:
    # A provider body can contain identifiers or arbitrary text. Retain only fixed labels.
    fallback = f"signing_http_{response.status_code}"
    try:
        body = json.loads(_read_signing_body(response))
    except (ValueError, httpx2.RequestError):
        return fallback
    detail = body.get("detail") if isinstance(body, dict) else None
    if not isinstance(detail, dict):
        return fallback
    if detail.get("status") in ("missing_permissions", "missing_permission"):
        message = detail.get("message")
        if isinstance(message, str):
            for scope in ("convai_read", "convai_write"):
                if scope in message:
                    return f"{fallback}_missing_{scope}"
        return f"{fallback}_missing_permission"
    if detail.get("status") in ("invalid_api_key", "quota_exceeded", "agent_not_found"):
        return f"{fallback}_{detail['status']}"
    return fallback


def signed_url(
    client: httpx2.Client, key: str, agent_id: str, *, version_id: str | None = None
) -> str:
    params = {"agent_id": agent_id}
    if version_id is not None:
        params["version_id"] = version_id
    with client.stream(
        "GET",
        _SIGN_URL,
        params=params,
        headers={"xi-api-key": key},
        follow_redirects=False,
    ) as response:
        if not response.is_success:
            raise SigningRejected(response, _signing_rejection(response))
        document = _read_signing_body(response)
    try:
        data = json.loads(document)
    except ValueError:
        raise InvalidSignedUrl("Invalid signed URL response") from None
    url = data.get("signed_url") if isinstance(data, dict) else None
    if not isinstance(url, str):
        raise InvalidSignedUrl("Invalid signed URL response")
    try:
        target = urlsplit(url)
        port = target.port
    except ValueError:
        raise InvalidSignedUrl("Unexpected ElevenLabs WebSocket destination") from None
    signatures = parse_qs(target.query).get("conversation_signature", [])
    if (
        target.scheme != "wss"
        or target.hostname != _HOST
        or port not in (None, 443)
        or target.path != _SOCKET_PATH
        or target.username is not None
        or target.password is not None
        or target.fragment
        or len(signatures) != 1
        or not signatures[0]
    ):
        raise InvalidSignedUrl("Unexpected ElevenLabs WebSocket destination")
    return url


def transport_failure(error: Exception) -> str:
    if isinstance(error, SigningRejected):
        return error.detail
    if isinstance(error, InvalidSignedUrl):
        return "invalid_signed_url"
    if isinstance(error, httpx2.RequestError):
        return "signing_network_error"
    if isinstance(error, InvalidStatus):
        return f"websocket_http_{error.response.status_code}"
    if isinstance(error, ssl.SSLError):
        return "websocket_tls_error"
    if isinstance(error, WebSocketException):
        return "websocket_protocol_error"
    if isinstance(error, OSError):
        return "websocket_network_error"
    return "invalid_or_unavailable_transport"


def check_signing(
    client: httpx2.Client,
    key: str,
    agent_ids: Mapping[str, str],
    versions: Mapping[str, str] | None = None,
) -> dict[str, str]:
    versions = versions or {}
    checks = {}
    for role, agent_id in agent_ids.items():
        try:
            signed_url(client, key, agent_id, version_id=versions.get(role))
        except (httpx2.HTTPError, InvalidSignedUrl) as error:
            checks[role] = transport_failure(error)
        else:
            checks[role] = "signed_url_ready"
    return checks


@contextmanager
def open_elevenlabs(
    key: str, agent_id: str, *, version_id: str | None = None
) -> Iterator[EventSocket]:
    with httpx2.Client(timeout=8, trust_env=False) as client:
        url = signed_url(client, key, agent_id, version_id=version_id)
    # A preconnected socket pins the destination and disables WebSocket redirects.
    with (
        socket.create_connection((_HOST, 443), timeout=8) as tcp,
        connect(
            url,
            sock=tcp,
            proxy=None,
            open_timeout=8,
            close_timeout=3,
            max_size=1_048_576,
            max_queue=16,
            logger=_QUIET,
        ) as connection,
    ):
        yield connection


def main() -> None:
    parser = argparse.ArgumentParser(description="Check access without opening conversations.")
    parser.add_argument("--reference", required=True)
    parser.add_argument("--candidate", required=True)
    args = parser.parse_args()
    key = sys.stdin.read(513).strip()
    agent_ids = {"reference": args.reference, "candidate": args.candidate}
    if not key or len(key) > 512 or not all(map(valid_agent_id, agent_ids.values())):
        parser.error("Provide a key and both private test agent IDs.")
    try:
        versions = configured_versions(os.environ)
    except ValueError as error:
        parser.error(str(error))
    with httpx2.Client(timeout=8, trust_env=False) as client:
        checks = check_signing(client, key, agent_ids, versions)
    ready = all(status == "signed_url_ready" for status in checks.values())
    print(
        json.dumps(
            {
                "mode": "t09-check-connection",
                "ready": ready,
                "version_pinning": bool(versions),
                **checks,
            },
            indent=2,
        )
    )
    if not ready:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
