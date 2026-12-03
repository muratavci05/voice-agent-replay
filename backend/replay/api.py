from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg import OperationalError

from .contracts import (
    BookingState,
    CommittedOperation,
    ConfirmRequest,
    ErrorCode,
    ReplayError,
    UnconfirmedOperation,
)
from .database import Database
from .service import BookingService

_ERROR_STATUS: dict[ErrorCode, int] = {
    "authentication_required": 401,
    "run_not_found": 404,
    "booking_not_found": 404,
    "idempotency_conflict": 409,
    "approval_invalid": 403,
    "approval_consumed": 409,
    "proposal_stale": 409,
    "booking_changed": 409,
    "response_timeout": 504,
    "database_unavailable": 503,
}

_bearer = HTTPBearer(auto_error=False)


def _require_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> str:
    if credentials is None or len(credentials.credentials) > 512:
        raise ReplayError("authentication_required")
    return credentials.credentials


type RunToken = Annotated[str, Depends(_require_token)]


def _error_response(code: ErrorCode) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if code == "authentication_required":
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        {"detail": {"code": code}}, status_code=_ERROR_STATUS[code], headers=headers
    )


def create_app(
    database: Database,
    *,
    after_commit: Callable[[CommittedOperation], None] | None = None,
) -> FastAPI:
    app = FastAPI(title="Voice Agent Replay")
    service = BookingService(database)

    @app.exception_handler(ReplayError)
    async def handle_replay_error(_request: Request, error: ReplayError) -> JSONResponse:
        return _error_response(error.code)

    @app.exception_handler(OperationalError)
    async def handle_database_error(_request: Request, _error: OperationalError) -> JSONResponse:
        return _error_response("database_unavailable")

    @app.post("/runs/{run_id}/proposals/{proposal_id}/confirm")
    def confirm(
        run_id: UUID, proposal_id: UUID, body: ConfirmRequest, token: RunToken, response: Response
    ) -> CommittedOperation:
        result = service.confirm(run_id, token, proposal_id, body)
        if after_commit is not None and not result.replayed:
            after_commit(result.operation)
        response.headers["Cache-Control"] = "no-store"
        return result.operation

    @app.get(
        "/runs/{run_id}/operations/{operation_id}",
        responses={202: {"model": UnconfirmedOperation, "description": "No committed result yet"}},
    )
    def operation_status(
        run_id: UUID, operation_id: UUID, token: RunToken, response: Response
    ) -> CommittedOperation | UnconfirmedOperation:
        response.headers["Cache-Control"] = "no-store"
        operation = service.find_operation(run_id, token, operation_id)
        if operation is None:
            response.status_code = 202
            return UnconfirmedOperation(operation_id=operation_id)
        return operation

    @app.get("/runs/{run_id}/bookings/{code}")
    def booking(run_id: UUID, code: str, token: RunToken, response: Response) -> BookingState:
        response.headers["Cache-Control"] = "no-store"
        return service.find_booking(run_id, token, code)

    return app
