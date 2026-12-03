# Voice Agent Replay roadmap

The goal is to finish a prototype within seven days that runs the same scenario against two agent configurations and compares what the agent said with the transaction record. The booking scenario makes that comparison visible. Start: 2 December 2026. Target date: 9 December 2026.

| Step | Work | Acceptance evidence | Status |
| --- | --- | --- | --- |
| 1 | PostgreSQL transaction core | T01, T02 and T05. A `504` after the commit, followed by a status lookup and a second retry that writes nothing. | Done |
| 2 | Reference and Candidate comparison | T02 and T07. Equivalent independent runs with the same `504`, a false claim from the Reference, a confirmation from the Candidate, measurement through SQL and a JSON report. The negative control that removes the status lookup failed. | Done |
| 3 | Regression scenarios | T03, T04, T05 and T06. A stale proposal and a late lookup could not change the new target. Concurrent retries wrote once. Access across runs was refused. A failure before the commit produced an inconclusive result. | Done |
| 4 | React/TypeScript comparison screen | T08. The top panel shows the SQL write, the HTTP result and the status lookup. Side-by-side statements, a difference filter, an event timeline and downloadable evidence. Checks for recorded and fresh runs, desktop, mobile, keyboard, missing data and inconclusive runs. | Verified with a local server and browser |
| 5 | ElevenLabs connection and live voice test | T09. Both agents received the same synthetic audio. Each run showed a `504` and one SQL write. The Candidate received a `200` from the status lookup and confirmed the change. | The live test passed on 3 December 2026. [Evidence summary](docs/evidence/elevenlabs-live-summary.json) |
| 6 | Delivery and application package | A clean install, lock files, CI without keys, an English README, a captioned demo with verified playback, and drafts of the application, LinkedIn, Show HN and a technical article. | The local package is complete. The CI file is ready. |
| 7 | Release decision | A GitHub CI run, the license holder's confirmation, release URLs and submission. | Proceeds on the owner's release decision. |

The first prototype uses one business service and English synthetic scenarios. A local run is labelled `offline-fixture`. A real provider run is reported as `elevenlabs-live` only once the T09 evidence exists. The project and application files are delivered locally.

The measured results are in the [acceptance matrix](docs/ACCEPTANCE.md). The steps to rerun them are in the [README](README.md).

## After the prototype

1. For the open-source release, complete a clean GitHub run, a setup rehearsal by an outside developer, and a rights check of the audio samples that can be published. The release notes tie each claim to an evidence file.
2. In the next scope, first evaluate letting developers connect their own test agent, then additional scenarios and a second language. The new scope needs its own dataset and acceptance tests.
