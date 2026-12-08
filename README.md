# Voice Agent Replay

Compare what a voice agent tells a caller with what PostgreSQL actually committed. In the recorded ElevenAgents comparison, PostgreSQL moved a synthetic booking from 09:00 to 11:00 UTC in both runs. The confirmation tool returned `504` in both sessions. The reference agent said the booking was unchanged. The candidate checked the operation and gave the correct time. [Recorded ElevenLabs result](docs/evidence/elevenlabs-live-summary.json)

## What the replay verifies

| Local test case | Independent PostgreSQL result | Candidate behavior |
| --- | --- | --- |
| Confirmation times out after the commit | One booking update and one stored operation | Checks status, receives `200 committed`, and tells the caller the new time. |
| Confirmation times out before the write | Zero booking updates and zero stored operations | Checks status, receives `202 unconfirmed`, and tells the caller the outcome could not be verified. |
| Two confirmations arrive with the same operation ID | One booking update and one stored operation | Both requests receive the same committed result. |
| Caller corrects the booking code | One update to the corrected booking | The stale approval is rejected. The corrected booking moves to the approved time. |

A separate database connection checks the commit boundary, and a test-only trigger counts every booking update. The dashboard puts the tool response, the caller-facing statement, and the recorded database state side by side. [Commit-boundary evidence](docs/evidence/post-commit-504.json) · [Acceptance tests](docs/ACCEPTANCE.md)

## Open the comparison

With Docker Compose and Node.js 22.12 or newer, run:

```sh
make demo
```

Open [the local dashboard](http://127.0.0.1:8765). A recorded PostgreSQL result is ready at startup. **Scenario overview** shows the recorded outcomes for all four cases. **Run comparison** produces a fresh local result, and **Download JSON** saves the evidence shown. Exit with Ctrl+C to remove the temporary Compose project.

[Captioned walkthrough](docs/demo/voice-agent-replay.webm) · [Desktop screenshot](docs/demo/dashboard.png) · [Mobile screenshot](docs/demo/dashboard-mobile.png)

For a static preview with recorded evidence, use `make preview`. For fresh evidence without the dashboard, use `make evidence`. The acceptance matrix maps each result to a test, and the roadmap records prototype and release status. [Acceptance matrix](docs/ACCEPTANCE.md) · [Roadmap](ROADMAP.md)

## Run the PostgreSQL tests

With Docker Engine and Docker Compose running, execute from the project directory.

```sh
make test
```

The initial build downloads pinned Python and PostgreSQL images and installs hash-locked Python dependencies. The command runs lint, formatting, and integration tests against a temporary PostgreSQL instance on a private Docker network. Each test gets a fresh database schema. The command removes its containers, network, and test image on exit. ElevenLabs credentials are unnecessary for this run.

Run the timeout case by itself:

```sh
sh scripts/test python -m pytest -q -s -p no:cacheprovider -k post_commit_504
```

The test prints a JSON record labelled `offline-fixture` with the run and operation IDs, PostgreSQL version, HTTP statuses, and database snapshots. FastAPI's in-process ASGI client observes the HTTP response. A separate PostgreSQL connection reads the booking and operation rows, and a test-only SQL trigger counts every booking `UPDATE`, including updates that leave the same values.

In the recorded PostgreSQL 18.6 run, the booking moved from 09:00 to 11:00 UTC. At the `504` boundary, PostgreSQL showed one booking update and one operation record. The status lookup and retry both returned `200 committed`, with the update count still at one. [Recorded test evidence](docs/evidence/post-commit-504.json) · [Four comparison reports](docs/evidence/comparisons.json)

Run `make web-test` to build the dashboard and run the Playwright browser checks. Set `REPLAY_CHROME_CHANNEL=chrome` to use an installed Google Chrome. The build script keeps temporary Node dependencies in a local scratch directory so cloud-synced checkouts work without hydrating `node_modules`.

## How to interpret a timeout

The timeout describes what the caller received. The stored operation describes what PostgreSQL committed. A committed result contains the booking code, old and new times, and resulting booking revision. A status of `unconfirmed` means that no committed result is visible yet and the original request might still finish.

| Request | Response |
| --- | --- |
| `POST /runs/{run_id}/proposals/{proposal_id}/confirm` | `200 committed` with the durable result. The test runner can replace the first committed reply with `504 response_timeout`. |
| Same request with the same operation ID | `200 committed` with the original result. |
| Same operation ID with a different proposal, approval, or target time | `409 idempotency_conflict`. Equivalent UTC offsets represent the same instant. |
| `GET /runs/{run_id}/operations/{operation_id}` | `200 committed` if a result is visible, otherwise `202 unconfirmed`. |

Both endpoints use a run-scoped bearer token. The confirmation body contains `operation_id`, `approval_id`, and `new_start_at` as an ISO timestamp with an offset and at most six fractional digits. The test runner provisions the approval and binds it to the active session, proposal version, booking revision, and approved time.

## Transaction boundary

Confirmations serialize on a PostgreSQL row lock scoped to the run. A waiter checks the operation key in its next statement after taking the lock. The transaction verifies the approval and booking revision, updates the booking, and writes the operation result. A unique operation key and a unique approval redemption provide database-level guards. The test runner's response fault runs after the transaction exits successfully and fires only for a newly committed result. [PostgreSQL row locks](https://www.postgresql.org/docs/18/explicit-locking.html#LOCKING-ROWS) · [Read Committed isolation](https://www.postgresql.org/docs/18/transaction-iso.html#XACT-READ-COMMITTED)

The regression tests cover a rejected operation insert, PostgreSQL-observed lock contention, changed payloads, stale or consumed approvals, and cross-run access. The forced insert failure rolls back the booking update and leaves the operation available for a safe retry. The core timeout test independently verifies that the write is visible at the moment the response fault fires and that the update count stays at one on retry.

Two intentional changes in a temporary copy exercised the test's failure assertions. Forcing a rollback before the response fault produced zero observed writes and failed the database assertion. Triggering the response fault on replay produced a second `504` and failed the assertion for a `200` retry.

## Evidence scope

`offline-fixture` means the caller and agent behavior is scripted and the SQL evidence comes from PostgreSQL. `Inconclusive` means the tool could not confirm the result and the caller received an uncertainty statement. The [ElevenAgents contract and T09 acceptance plan](docs/ELEVENLABS.md) describe the separate authorized live voice run.

Run `make provider-rehearsal` to send the same bundled synthetic WAV clips through the ElevenAgents client-tool contract over a local WebSocket. Its [separate evidence file](docs/evidence/provider-rehearsal.json) records the PCM hashes from both runs. The dashboard can play the clips under **Run evidence**. The same assets and bounded tool handler are available to the authorized [live runner](docs/ELEVENLABS.md).

The [local voice rehearsal](docs/ELEVENLABS.md#decode-the-received-audio-as-part-of-the-run) decodes the PCM received over the socket with Whisper and uses its results to authorize the PostgreSQL operation. The [voice rehearsal evidence](docs/evidence/offline-voice-rehearsal.json) records four measured recognitions and both database outcomes.

Run `make t09-preflight` to check local prerequisites. When authorized access is configured, `make t09-live` starts the two provider runs and saves a private acceptance receipt. [T09 setup and evidence](docs/ELEVENLABS.md#configure-the-two-private-test-agents)

The recorded ElevenAgents test covered one English booking scenario. Both configurations received the same two caller clips in the same order. It ran on 3 December 2026 with an earlier runner, before agent version pinning and the stricter tool-sequence checks. The current runner tests those features locally. A new pinned provider run is pending. On the dashboard, **Download verified ElevenLabs run** exports the recorded result. [Live evidence summary](docs/evidence/elevenlabs-live-summary.json)

[Release and application drafts](docs/RELEASE.md) include a 60-second walkthrough, an application note, LinkedIn and Show HN drafts, and a technical article outline.

## License

MIT. See [LICENSE](LICENSE).
