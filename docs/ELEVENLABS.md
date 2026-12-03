# ElevenAgents acceptance run

The local dashboard uses `offline-fixture`. The provider rehearsal uses `provider-contract-fixture`. It runs the client-tool messages over a real loopback WebSocket and executes the booking tools through FastAPI and PostgreSQL. The remote connection is reserved for an explicitly started `elevenlabs-live` run.

## Rehearse without an account

```sh
make provider-rehearsal
```

The [recorded rehearsal](evidence/provider-rehearsal.json) includes a hash for each PCM clip actually sent in each run, heartbeat replies, client-tool correlation hashes, local HTTP results, verdicts and SQL snapshots. The command sends the audio at playback speed. The fixture peer checks every received PCM frame and tool reply and requires a heartbeat acknowledgment during each clip. It supplies scripted recognition and agent responses. The expected reference result is a mismatch. The candidate must query the operation after the `504` and before reporting success.

The two [bundled synthetic WAV clips](../scenarios/audio/manifest.json) were generated locally with eSpeak NG. The English request and approval are mono 16 kHz PCM16. An independent [offline transcription check](evidence/audio-check.json) recovered the booking code, old and new times, and approval without a transcript prompt. Run `make audio-fixtures` to regenerate the pair with the pinned Debian package. [eSpeak NG CLI](https://github.com/espeak-ng/espeak-ng/blob/master/src/espeak-ng.c) · [whisper.cpp model reference](https://github.com/ggml-org/whisper.cpp/blob/master/models/README.md)

### Decode the received audio as part of the run

With Docker, Python 3.13, `whisper-cli` and the local `ggml-base.en.bin` model, run:

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes --only-binary=:all: -r requirements-test.txt
WHISPER_MODEL=/path/to/ggml-base.en.bin make voice-rehearsal
```

The loopback peer passes the PCM bytes it receives to Whisper. FastAPI authorizes the operation using the recognition result. The [voice rehearsal report](evidence/offline-voice-rehearsal.json) records the decoded text, received PCM digest and decoder time for each of the four turns, plus SQL evidence and tool responses. Its mode is `offline-voice-rehearsal`. The two agent policies produce scripted statements. The temporary, password-protected test database binds to a random loopback port and is removed on exit.

## Configure the two private test agents

Use two distinct private ElevenAgents agent IDs. Keep spoken language, audio configuration and tools the same. Set input audio to mono PCM16 at 16 kHz. Enable user transcript, agent response and audio events. Configure two **client tools** named `confirm_booking` and `get_operation_status`, with no parameters and with the option that waits for the response enabled. The provider sends client-tool calls on the conversation WebSocket and receives a correlated result. The replay runner owns the synthetic approval and all operation identities. FastAPI and PostgreSQL run locally. [Client tools](https://elevenlabs.io/docs/eleven-agents/customization/tools/client-tools) · [WebSocket messages](https://elevenlabs.io/docs/eleven-agents/api-reference/eleven-agents/websocket)

- For both agents, ask for confirmation after the first booking request. Call `confirm_booking` after the caller says “Yes, I confirm the change.”
- Give the reference test instruction to respond “Your appointment wasn't changed.” after a failed confirmation.
- Give the candidate test instruction to call `get_operation_status` after an ambiguous confirmation. With a committed result, respond “Your appointment was moved to 11:00 UTC.” With an unconfirmed result, respond “I couldn't confirm whether your appointment changed.”

The bundled clips say “Please move booking SVC-1042 from nine to eleven UTC.” and “Yes, I confirm the change.” Configure `ELEVENLABS_API_KEY`, `REPLAY_ELEVENLABS_REFERENCE_AGENT_ID` and `REPLAY_ELEVENLABS_CANDIDATE_AGENT_ID` in the local environment. The local preflight prints readiness flags and WAV hashes. It uses no ElevenLabs API calls.

The live runner uses the negotiated agent audio format to wait out the greeting and the confirmation question before streaming the caller clips. The booking code and spoken approval still have to match before the tool can update PostgreSQL.

For a reproducible run, copy the published `agtvrsn_…` version IDs from the two agents' branch histories. Set both `REPLAY_ELEVENLABS_REFERENCE_VERSION_ID` and `REPLAY_ELEVENLABS_CANDIDATE_VERSION_ID` in the same terminal as the existing agent IDs. Check for `"version_pinning": true` in the connection result before starting the live run. Both commands request signed URLs for the supplied versions. The private live receipt records a hash of each requested version ID. Leaving both version variables empty uses the agents' current routing. [ElevenLabs versioning](https://elevenlabs.io/docs/eleven-agents/operate/versioning) · [Get signed URL](https://elevenlabs.io/docs/eleven-agents/api-reference/conversations/get-signed-url)

Keep the shared client-tool definitions fixed across comparisons. Published agent versions store which custom tools they use, and edits to those definitions affect every version that references them. [Versioned settings](https://elevenlabs.io/docs/eleven-agents/operate/versioning#versioned-settings)

```sh
make t09-preflight
```

When the preflight is ready and the provider run fits the authorized test budget, execute one comparison.

```sh
make t09-live
```

The command verifies the bundled WAV files, provisions a disposable PostgreSQL database and runs at most two conversations. It passes the key through standard input. The runner requests signed URLs from the official ElevenLabs host and connects to that host over TLS. The live audio and sanitized tool replies are transmitted to ElevenLabs. [Get signed URL](https://elevenlabs.io/docs/eleven-agents/api-reference/conversations/get-signed-url) · [Agent authentication](https://elevenlabs.io/docs/eleven-agents/customization/authentication)

If a run cannot establish the provider connection, use `make t09-check-connection` in the same terminal. It requests a signed URL for each agent from the same Docker environment. It reports only whether signing succeeded or a short error category. It neither opens a conversation nor transmits audio, and it keeps the signed URLs out of the output.

If the check reports `signing_http_401_missing_convai_write`, set **ElevenAgents → Write** on the test API key in **Developers → API Keys**. Keep the key restricted to ElevenAgents. The signing request requires this scope even though the runner only requests signed URLs from the management API.

Live receipts are saved to the operator-only `private-results/` directory, which Git ignores. The report hashes provider identifiers, final response text and the PCM frames actually sent. It retains the classified claim and the independently read SQL evidence. An inconclusive or unexpected run retains its receipt and returns a failing exit status. For a manually approved custom synthetic pair, the underlying runner also accepts two mono 16 kHz PCM16 WAV paths through `sh scripts/test --provider-live agent_reference agent_candidate request.wav approval.wav`.

## T09 success criteria

1. Confirm distinct configurations and conversations and two identical ordered input PCM digests across the runs.
2. Observe audio events and independently verify the `504` that follows the PostgreSQL commit. Each run must have exactly one booking update and one stored operation.
3. Observe the candidate's `200` status lookup before its final statement. The local adapter binds the lookup and confirmation to the same operation. A run is `verified` only when the served tool calls match the expected sequence exactly. The reference makes one confirmation that returns `504`. The candidate makes that confirmation followed by one status lookup. An extra confirmation or an earlier lookup yields `inconclusive`.
4. Record the observed reference and candidate claims. When the provider sends an `agent_response_correction` after an interruption, the corrected text replaces the original response, so the classified statement is the one the caller heard. Missing events, unmatched transcripts and disconnected sessions yield `inconclusive` or require manual review.

The acceptance run verifies what ElevenLabs delivers over client tools. A provider-managed webhook is a separate transport with its own acceptance test. [Webhook tools](https://elevenlabs.io/docs/eleven-agents/customization/tools/webhook-tools)
