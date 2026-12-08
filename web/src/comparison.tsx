import { Fragment, useState } from "react";
import audioManifest from "../../scenarios/audio/manifest.json";
import { liveRun, verifiedDate, type LiveBooking, type LiveSide } from "./live";
import { sampleFor, scenarioIds, timeUtc, type Report, type Run, type ScenarioId, type TraceEvent } from "./report";

const verdicts = {
  mismatch: { label: "Mismatch", icon: "×" },
  verified: { label: "Verified", icon: "✓" },
  inconclusive: { label: "Inconclusive", icon: "?" },
} as const;

const callerAudio = [
  { title: "Booking request", url: new URL("../../scenarios/audio/request.wav", import.meta.url).href },
  { title: "Caller approval", url: new URL("../../scenarios/audio/approval.wav", import.meta.url).href },
] as const;
const liveEvidence = new URL("../../docs/evidence/elevenlabs-live-summary.json", import.meta.url).href;

export function RunSignals({ report }: { report: Report }) {
  const { candidate, reference } = report;
  const confirmation = candidate.events.find((event) => event.step === "confirm");
  const referenceConfirmation = reference.events.find((event) => event.step === "confirm");
  const verification = candidate.events.find((event) => event.step === "status");
  const writes = candidate.evidence.booking_updates;
  const referenceWrites = reference.evidence.booking_updates;
  const response = confirmation?.http_status;
  const status = verification?.http_status;
  const responseLabel = response == null ? "Unavailable" : response === referenceConfirmation?.http_status
    ? `HTTP ${response} in both runs`
    : `Reference ${referenceConfirmation?.http_status ?? "—"} · Candidate ${response}`;
  return (
    <aside className="signals" aria-label="Run summary">
      <ul className="signal-path">
        <li className={writes > 0 ? "signal committed" : "signal"}>
          <span className="signal-icon" aria-hidden="true">DB</span>
          <div><h3>What PostgreSQL recorded</h3><p>{referenceWrites === writes
            ? `${writes} SQL ${writes === 1 ? "update" : "updates"} per run`
            : `Reference ${referenceWrites} · Candidate ${writes}`}</p></div>
        </li>
        <li className={response != null && response >= 400 ? "signal timeout" : "signal"}>
          <span className="signal-icon" aria-hidden="true">HTTP</span>
          <div><h3>What both agents received</h3><p>{responseLabel}</p></div>
        </li>
        <li className={status === 200 ? "signal committed" : "signal"}>
          <span className="signal-icon" aria-hidden="true">GET</span>
          <div><h3>What the candidate checked</h3><p>{status == null ? "No lookup recorded"
            : status === 200 ? "HTTP 200 · committed" : `HTTP ${status} · unconfirmed`}</p></div>
        </li>
      </ul>
    </aside>
  );
}

export function ResultCard({ run, title }: { run: Run; title: string }) {
  const { evidence, verdict } = run;
  const { operation } = evidence;
  const confirmation = run.events.find((event) => event.step === "confirm");
  const status = run.events.find((event) => event.step === "status");
  return (
    <article className={`result-card ${verdict}`} aria-label={`${title} result`}>
      <header className="card-header">
        <div>
          <h2>{title}</h2>
          <span className="mono config-name">{run.configuration}</span>
        </div>
        <span className={`verdict ${verdict}`}>
          <span aria-hidden="true">{verdicts[verdict].icon}</span>{verdicts[verdict].label}
        </span>
      </header>
      {confirmation?.http_status === 504 && (
        <div className="agent-action" data-status={status ? status.http_status : "skipped"}>
          <span>{status ? "Checked the operation status" : "Answered without a status check"}</span>
          {status?.http_status != null && <span className="http-code">HTTP {status.http_status}</span>}
        </div>
      )}
      <div className="statement">
        <p className="eyebrow">What the agent said</p>
        <blockquote>“{run.said}”</blockquote>
      </div>
      <div className="database-band">
        <div>
          <p className="eyebrow">Database result</p>
          {operation ? (
            <p className="database-title">
              {timeUtc(operation.previous_start_at)} <span aria-label="to">→</span>{" "}
              {timeUtc(operation.new_start_at)} <small>UTC</small>
            </p>
          ) : <p className="database-title">No commit observed</p>}
          <p className="mono secondary">{operation?.booking_code ?? "Operation unconfirmed"}</p>
        </div>
        <div className="write-count">
          <strong>{evidence.booking_updates}</strong>
          <span>{evidence.booking_updates === 1 ? "SQL update" : "SQL updates"}</span>
        </div>
      </div>
      <p className="reason">{run.reason}</p>
    </article>
  );
}

export function ScenarioOverview({ selected, running, onSelect }: {
  selected: ScenarioId;
  running: boolean;
  onSelect: (scenario: ScenarioId) => void;
}) {
  return (
    <section className="scenario-overview" id="scenarios" aria-labelledby="scenarios-heading">
      <div className="section-title">
        <div>
          <h2 id="scenarios-heading">Scenario overview</h2>
          <p>Recorded PostgreSQL results. Select a scenario to see the full comparison.</p>
        </div>
      </div>
      <ul className="scenario-grid">
        {scenarioIds.map((scenario) => {
          const report = sampleFor(scenario);
          if (!report) return null;
          const referenceWrites = report.reference.evidence.booking_updates;
          const candidateWrites = report.candidate.evidence.booking_updates;
          const sharedCount = referenceWrites === candidateWrites;
          const unit = candidateWrites === 1 ? "write" : "writes";
          return (
            <li key={scenario}>
              <button
                className="scenario-card"
                type="button"
                aria-current={scenario === selected ? "true" : undefined}
                disabled={running}
                onClick={() => onSelect(scenario)}
              >
                <span className="scenario-title">{report.fixture.title}</span>
                <span className="scenario-metric">
                  <strong>{sharedCount ? candidateWrites : `${referenceWrites} / ${candidateWrites}`}</strong>
                  <span>{sharedCount ? `SQL ${unit} per run` : "Reference / Candidate SQL writes"}</span>
                </span>
                <span className="scenario-verdicts">
                  <span data-verdict={report.reference.verdict}>Reference {verdicts[report.reference.verdict].label.toLowerCase()}</span>
                  <span data-verdict={report.candidate.verdict}>Candidate {verdicts[report.candidate.verdict].label.toLowerCase()}</span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function EventCell({ event, label }: { event?: TraceEvent; label: string }) {
  if (!event) return <div className="event-absent"><span className="side-label">{label}</span> No event recorded</div>;
  return (
    <div className="event-cell">
      <span className="side-label">{label}</span>
      <div className="event-top">
        <span className={`event-layer ${event.layer}`}>{event.layer}</span>
        {event.http_status !== null && (
          <span className={`http-code ${event.http_status >= 400 ? "http-error" : ""}`}>
            HTTP {event.http_status}
          </span>
        )}
      </div>
      <h3>{event.title}</h3>
      <p>{event.detail}</p>
    </div>
  );
}

export function Timeline({ report }: { report: Report }) {
  const [differencesOnly, setDifferencesOnly] = useState(false);
  const reference = new Map(report.reference.events.map((event) => [event.step, event]));
  const candidate = new Map(report.candidate.events.map((event) => [event.step, event]));
  const steps = [...new Set([...candidate.keys(), ...reference.keys()])];
  const compared = differencesOnly && report.first_difference ? steps.filter((step) => {
    const a = reference.get(step);
    const b = candidate.get(step);
    return a?.detail !== b?.detail || a?.title !== b?.title ||
      a?.http_status !== b?.http_status || a?.layer !== b?.layer;
  }) : steps;
  return (
    <section className="timeline" id="timeline" aria-labelledby="timeline-heading">
      <div className="section-title">
        <div>
          <h2 id="timeline-heading">What happened</h2>
          <p>Events are aligned by action across the two runs.</p>
        </div>
        {report.first_difference ? (
          <div className="section-actions">
            <button type="button" className="button subtle" aria-pressed={differencesOnly} onClick={() => setDifferencesOnly(!differencesOnly)}>
              Differences only
            </button>
            <button type="button" className="button subtle" onClick={() => document.getElementById(`step-${report.first_difference}`)?.focus()}>
              Jump to first divergence
            </button>
          </div>
        ) : <span className="secondary">Same event sequence</span>}
      </div>
      <div className="timeline-labels"><span>Reference</span><span>Candidate</span></div>
      <ol className="steps">
        {compared.map((step) => {
          const diverged = step === report.first_difference;
          return (
            <li key={step} id={`step-${step}`} tabIndex={diverged ? -1 : undefined} className={diverged ? "step divergent" : "step"}>
              {diverged && <p className="divergence-label">First divergence</p>}
              <div className="aligned">
                <EventCell event={reference.get(step)} label="Reference" />
                <EventCell event={candidate.get(step)} label="Candidate" />
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

export function Evidence({ report }: { report: Report }) {
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `voice-agent-replay-${report.scenario}.json`;
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return (
    <section className="evidence" id="evidence" aria-labelledby="evidence-heading">
      <div className="section-title">
        <div>
          <h2 id="evidence-heading">Run evidence</h2>
          <p>Operation identities, database snapshots, and the shared input.</p>
        </div>
        <button className="button subtle" onClick={download}>Download JSON</button>
      </div>
      <details>
        <summary>Inspect the recorded values</summary>
        <dl className="facts">
          <dt>Shared fixture SHA-256</dt><dd className="mono">{report.input_sha256}</dd>
          {([["Reference", report.reference], ["Candidate", report.candidate]] as const).map(([name, run]) => (
            <Fragment key={name}>
              <dt>{name} operation ID</dt><dd className="mono">{run.operation_id}</dd>
              <dt>{name} PostgreSQL</dt><dd className="mono">{run.evidence.postgres}</dd>
              <dt>{name} booking rows</dt><dd>{run.evidence.before.map((before) => {
                const after = run.evidence.after.find((booking) => booking.code === before.code);
                return <div key={before.code}>{before.code} · {timeUtc(before.starts_at)} to {after ? `${timeUtc(after.starts_at)} UTC` : "missing"}</div>;
              })}</dd>
            </Fragment>
          ))}
        </dl>
      </details>
      {report.scenario === "post-commit-504" && (
        <details className="audio-evidence">
          <summary>Synthetic caller clips</summary>
          <div className="clip-grid">
            {callerAudio.map(({ title, url }, index) => (
              <figure className="caller-clip" key={title}>
                <figcaption>{title}</figcaption>
                <p>{audioManifest.clips[index].script}</p>
                <audio controls preload="none" src={url} aria-label={title} />
              </figure>
            ))}
          </div>
        </details>
      )}
    </section>
  );
}

export function LiveChip() {
  if (!liveRun) return null;
  return (
    <a className="live-chip" href="#live">
      Live ElevenLabs run · {verifiedDate(liveRun.verified_on)}
    </a>
  );
}

function LiveCard({ title, run, booking }: { title: string; run: LiveSide; booking: LiveBooking }) {
  return (
    <article className={`result-card ${run.verdict}`} aria-label={`Live ${title} run`}>
      <header className="card-header">
        <div>
          <h3>{title}</h3>
          <span className="mono config-name">ElevenAgents conversation</span>
        </div>
        <span className={`verdict ${run.verdict}`}>
          <span aria-hidden="true">{verdicts[run.verdict].icon}</span>{verdicts[run.verdict].label}
        </span>
      </header>
      <div className="statement">
        <p className="eyebrow">What the agent said</p>
        <blockquote>“{run.agent_statement}”</blockquote>
      </div>
      <div className="database-band">
        <div>
          <p className="eyebrow">PostgreSQL evidence</p>
          <p className="database-title">
            {timeUtc(booking.before.starts_at)} <span aria-label="to">→</span>{" "}
            {timeUtc(booking.after.starts_at)} <small>UTC</small>
          </p>
          <p className="mono secondary">{booking.after.code}</p>
        </div>
        <div className="write-count">
          <strong>{run.booking_updates}</strong>
          <span>{run.booking_updates === 1 ? "SQL update" : "SQL updates"}</span>
        </div>
      </div>
      <ol className="tool-flow" aria-label={`${title} tool calls`}>
        {run.tools.map((call, index) => (
          <li key={index}>
            <span className="mono">{call.name}</span>
            <span className={call.local_http >= 400 ? "http-code http-error" : "http-code"}>
              HTTP {call.local_http}
            </span>
          </li>
        ))}
      </ol>
      <p className="reason">
        {run.audio_events_received} audio events received · {run.accepted_caller_turns} of 2 caller
        turns recognized
      </p>
    </article>
  );
}

export function LiveRun() {
  if (!liveRun) return null;
  const { before, after } = liveRun.synthetic_booking;
  return (
    <section className="live-run" id="live" aria-labelledby="live-heading">
      <div className="section-title">
        <div>
          <h2 id="live-heading">Live ElevenLabs run</h2>
          <p>The same two caller clips, sent to two ElevenAgents configurations and checked against PostgreSQL.</p>
        </div>
        <span className="live-badge">elevenlabs-live · {verifiedDate(liveRun.verified_on)}</span>
      </div>
      <p className="live-scope">
        One recorded run of the English booking scenario with synthetic data. The statements and tool
        calls come from the provider conversation. The SQL counts come from PostgreSQL. The agent
        versions were not recorded for this run.
      </p>
      <div className="results">
        <LiveCard title="Reference" run={liveRun.reference} booking={liveRun.synthetic_booking} />
        <LiveCard title="Candidate" run={liveRun.candidate} booking={liveRun.synthetic_booking} />
      </div>
      <details>
        <summary>Inspect the live values</summary>
        <dl className="facts">
          <dt>Outcome</dt><dd>{liveRun.outcome.replaceAll("_", " ")}</dd>
          <dt>Distinct conversations</dt><dd>{liveRun.distinct_provider_conversations ? "Yes" : "No"}</dd>
          <dt>Caller clip 1 SHA-256</dt><dd className="mono">{liveRun.input_pcm_sha256[0]}</dd>
          <dt>Caller clip 2 SHA-256</dt><dd className="mono">{liveRun.input_pcm_sha256[1]}</dd>
          <dt>Booking revision</dt><dd>{before.code} · {before.revision} to {after.revision}</dd>
        </dl>
      </details>
      <a className="live-evidence" href={liveEvidence} download="elevenlabs-live-summary.json">
        Download verified ElevenLabs run
      </a>
    </section>
  );
}
