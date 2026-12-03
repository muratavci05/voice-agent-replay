FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS synthesizer

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        espeak-ng=1.51+dfsg-10+deb12u2 \
        espeak-ng-data=1.51+dfsg-10+deb12u2 \
        libespeak-ng1=1.51+dfsg-10+deb12u2 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /fixture
COPY scenarios/fixtures.json fixtures.json
COPY scripts/generate_audio.py generate_audio.py
RUN --network=none python generate_audio.py fixtures.json /audio

FROM scratch
COPY --from=synthesizer /audio/ /
