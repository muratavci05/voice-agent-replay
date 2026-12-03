import os
from contextlib import suppress
from pathlib import Path
from threading import BoundedSemaphore

import uvicorn
from fastapi import FastAPI, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .evaluation import Comparison, ScenarioId
from .runner import run_comparison


class CompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario: ScenarioId


def create_demo(dsn: str, web: Path | None = None) -> FastAPI:
    app = FastAPI(title="Voice Agent Replay | Local demo", docs_url=None, redoc_url=None)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )
    capacity = BoundedSemaphore(2)

    @app.get("/api/health")
    def health() -> dict[str, bool]:
        return {"local_replay": True}

    @app.post("/api/compare")
    def compare(body: CompareRequest, response: Response) -> Comparison:
        if not capacity.acquire(blocking=False):
            raise HTTPException(429, detail="A replay is already running. Try again shortly.")
        try:
            response.headers["Cache-Control"] = "no-store"
            return run_comparison(dsn, body.scenario)
        finally:
            capacity.release()

    if web is not None:
        app.mount("/", StaticFiles(directory=web, html=True), name="dashboard")
    return app


if __name__ == "__main__":
    with suppress(KeyboardInterrupt):
        uvicorn.run(
            create_demo(os.environ["TEST_DATABASE_URL"], Path("/demo-web")),
            host="0.0.0.0",
            port=8765,
            lifespan="off",
        )
