# Release and application drafts

This local review package includes the deterministic PostgreSQL demo and the verified ElevenAgents voice comparison.

## 60-second walkthrough

The [captioned screen recording](demo/voice-agent-replay.webm) shows a fresh local replay, the recorded live ElevenLabs run, the regression scenarios and the bundled caller audio controls. With `make demo` running in another terminal, reproduce the recording with `make demo-capture`. The table is the script for an optional narrated version.

| Time | Show | English narration |
| --- | --- | --- |
| 0–8 s | Reference statement and PostgreSQL evidence | “The reference agent told the caller their appointment wasn't changed. PostgreSQL shows it moved from nine to eleven.” |
| 8–18 s | Commit and HTTP 504 events | “Both runs were given the same input and used fresh booking data. In both runs, PostgreSQL committed before the tool returned a gateway timeout.” |
| 18–28 s | First divergence and candidate lookup | “The candidate checks the same operation ID before responding. PostgreSQL returns a committed result, and the caller hears that the appointment was moved.” |
| 28–40 s | Live ElevenLabs run | “The same two clips went to two live ElevenAgents. The reference still says nothing changed. The candidate looks up the operation first. PostgreSQL shows one update in each run.” |
| 40–53 s | Code correction and duplicate submit scenarios | “The other scenarios check a late booking lookup and concurrent retries. The SQL evidence shows which booking changed and how many updates occurred.” |
| 53–60 s | Run evidence and the local command | “Run the same tests with `make test`. The offline fixture uses scripted caller and agent behavior with a real PostgreSQL database.” |

## ElevenLabs application note

The project is prepared for the Full-Stack Engineer role listed in the Agents department. [Official ElevenLabs role](https://elevenlabs.io/careers/6a530871-b6c6-4783-ac6b-69cc3b084192/full-stack-engineer)

I built Voice Agent Replay to check what a voice agent tells a caller after a tool times out. In a live ElevenAgents test, I sent the same synthetic booking request and approval to two agent configurations. PostgreSQL committed the change once per run and the confirmation tool returned HTTP 504 in both. The Reference agent said the appointment hadn't changed. The Candidate queried the same operation, received HTTP 200, and told the caller the appointment was moved to 11:00 UTC. The project compares each response with an independent database read. The local dashboard and regression tests let developers reproduce the failure without a provider account. [Live evidence summary](evidence/elevenlabs-live-summary.json)

## LinkedIn draft

The reference agent told the caller their appointment hadn't changed. PostgreSQL showed it had.

I built Voice Agent Replay to put those two facts on one screen. Two policies receive the same input and the same post-commit HTTP 504. The candidate checks the operation status before it answers. The test records the transaction, the HTTP response, and the actual number of SQL updates.

I verified that divergence in two live ElevenAgents sessions with the same synthetic audio. Each session produced one database update. The offline fixture runs locally with `make test`. How do you verify what your agent actually did after a timeout?

## Show HN draft

**Show HN: Voice Agent Replay compares agent claims with committed database state**

I built a small experiment around a booking update that commits successfully while the tool returns a 504. The dashboard compares two deterministic policies against independently queried PostgreSQL state. You can inspect the status lookup, the final caller-facing statement, and whether retries caused a second write. There's a recorded example and a Docker-backed test suite that runs without an API key.

I would like feedback on the report format and which ambiguous tool outcomes you would test next.

## Technical article draft

### Test a voice agent when the tool times out after the database commit

A booking moved from 09:00 to 11:00 UTC, but the voice agent told the caller it stayed unchanged. I built Voice Agent Replay to reproduce that failure and compare what the caller hears against an independent database read.

The test inserts a fault at the HTTP response boundary. PostgreSQL commits the booking update and a durable operation record in one transaction. At the fault boundary, a separate connection verifies that the operation exists and the booking table has received exactly one update. The caller-facing tool then receives a `504`. A status lookup can read the durable result, and a retry with the same operation ID returns it without applying a second update. A different payload under the same ID produces a conflict.

The dashboard aligns the two runs at each action. Both start with the same data and receive the same timeout. The Reference says the booking stayed unchanged. The Candidate looks up the operation and reports the committed change. In the live ElevenAgents test, both configurations received the same two synthetic PCM clips and heard both caller turns. Their tool responses and final statements produced the same divergence measured in the local fixture. [Live evidence summary](evidence/elevenlabs-live-summary.json)

Run `make demo` to open the comparison and download the measured values. Run `make test` to check the write count, retry behavior, stale approvals and isolated access from a clean PostgreSQL instance. The tests also exercise a failed operation insert and two competing requests to show what the database guarantees under failure and concurrency. [Acceptance matrix](ACCEPTANCE.md)

## Static dashboard publication

The **Publish static dashboard** workflow builds the recorded dashboard from a clean checkout. After selecting **GitHub Actions** as the Pages source, dispatch the workflow from the default branch and use the deployment URL it returns. The hosted dashboard displays sample comparisons, the synthetic clips and the downloadable live summary. The local `make demo` command starts the PostgreSQL replay API. [Pages publishing source](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)

## Asset provenance

The two caller clips were synthesized from the project's original test dialogue using the pinned eSpeak NG voice and settings in the audio manifest. The screenshots and video show the local dashboard with synthetic data. The live summary contains the verified statements and measured test results. The dashboard build packages third-party license notices alongside the static files. [Audio manifest](../scenarios/audio/manifest.json) · [eSpeak NG source and licenses](https://github.com/espeak-ng/espeak-ng)

eSpeak NG is released under the GPL version 3 or later. This repository distributes only the generated WAV files. The synthesizer runs in an isolated build container that installs the pinned Debian package, and it is not part of the repository, the tests or the dashboard. The clips use the standard `en-us` voice, not a separately licensed voice. Generated speech is generally not treated as a derivative work of the program that produced it, but this note is not legal advice. Whoever publishes the repository should confirm that reading and keep the manifest as the record of how the clips were made.

## Review before publication

- The project is licensed under MIT in `LICENSE`. Confirm the copyright holder before publishing. The static build includes the bundled libraries’ license notices in `dist/THIRD_PARTY_NOTICES.txt`.
- Add the actual repository and demo URLs to channel drafts once a public release exists.
- Run the CI workflow in the destination repository and retain its result.
- Include the [live evidence summary](evidence/elevenlabs-live-summary.json) in the published materials once approved.
