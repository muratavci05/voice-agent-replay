FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    COVERAGE_FILE=/tmp/voice-agent-replay.coverage \
    RUFF_NO_CACHE=true

WORKDIR /app
COPY requirements-test.txt .
RUN python -m pip install --no-cache-dir --disable-pip-version-check \
    --root-user-action=ignore --require-hashes --only-binary=:all: -r requirements-test.txt

COPY pyproject.toml .
COPY backend backend
COPY tests tests
COPY scenarios scenarios

USER 10001:10001
CMD ["sh", "-ec", "ruff check && ruff format --check && exec python -m pytest -q -s -p no:cacheprovider --cov --cov-report=term-missing:skip-covered"]
