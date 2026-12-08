import { useEffect, useState } from "react";
import { Evidence, LiveChip, LiveRun, ResultCard, RunSignals, ScenarioOverview, Timeline } from "./comparison";
import { liveRun } from "./live";
import {
  defaultScenario,
  descriptions,
  reportSchema,
  sampleFor,
  scenarioIds,
  type Report,
  type ScenarioId,
} from "./report";

export function App() {
  const [selected, setSelected] = useState<ScenarioId>(defaultScenario);
  const [report, setReport] = useState<Report | null>(() => sampleFor(defaultScenario));
  const [availability, setAvailability] = useState<"checking" | "local" | "recorded">("checking");
  const [source, setSource] = useState<"recorded" | "fresh">("recorded");
  const [running, setRunning] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const request = new AbortController();
    fetch("./api/health", { signal: request.signal })
      .then(async (reply) => reply.ok && (await reply.json()).local_replay === true)
      .then((ready) => setAvailability(ready ? "local" : "recorded"))
      .catch(() => { if (!request.signal.aborted) setAvailability("recorded"); });
    return () => request.abort();
  }, []);

  function showRecorded(id: ScenarioId) {
    setSelected(id);
    setReport(sampleFor(id));
    setSource("recorded");
    setNotice("");
  }

  async function runComparison() {
    setRunning(true);
    setNotice("");
    try {
      const reply = await fetch("./api/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scenario: selected }),
        signal: AbortSignal.timeout(30_000),
      });
      if (!reply.ok) throw new Error("The local replay did not complete.");
      const validated = reportSchema.safeParse(await reply.json());
      if (!validated.success || validated.data.scenario !== selected) {
        throw new Error("The replay returned incomplete or unexpected evidence.");
      }
      setReport(validated.data);
      setSource("fresh");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "The replay could not be completed.");
    } finally {
      setRunning(false);
    }
  }

  const isReady = availability === "local";
  const showLive = liveRun !== null && report?.scenario === "post-commit-504";
  const showsBookingContradiction = report?.scenario === "post-commit-504"
    && report.reference.claim === "unchanged"
    && report.reference.evidence.operation !== null
    && report.candidate.verdict === "verified";
  const headline = showsBookingContradiction
    ? "The booking changed. One agent said it didn’t."
    : descriptions[selected].title;
  const summary = showsBookingContradiction
    ? "Both agents received a timeout after PostgreSQL saved the change. The candidate checked the operation before answering."
    : descriptions[selected].description;
  return (
    <>
      <a className="skip-link" href="#main">Skip to comparison</a>
      <header className="top">
        <div className="top-inner">
          <a className="brand" href="#main"><span className="mark" aria-hidden="true"><i /><i /><i /><i /><i /></span>Voice Agent Replay</a>
          <div className="header-right">
            {report && (
              <nav aria-label="Report sections">
                <a href="#scenarios">Scenarios</a>
                <a href="#timeline">Timeline</a>
                {showLive && <a href="#live">Live run</a>}
                <a href="#evidence">Evidence</a>
              </nav>
            )}
            <span className="mode"><span aria-hidden="true" />Scripted replay</span>
          </div>
        </div>
      </header>
      <main id="main">
        <section className="hero" aria-labelledby="page-title">
          <div className="hero-copy">
            <h1 id="page-title">{headline}</h1>
            <p>{summary}</p>
          </div>
        </section>

        <section className="run-controls" aria-label="Replay controls">
          <div className="scenario-field">
            <label htmlFor="scenario">Scenario</label>
            <div className="select-frame">
              <select id="scenario" value={selected} disabled={running} onChange={(event) => {
                const next = scenarioIds.find((id) => id === event.target.value);
                if (next) showRecorded(next);
              }}>
                {scenarioIds.map((id) => <option key={id} value={id}>{descriptions[id].title}</option>)}
              </select>
            </div>
          </div>
          <div className="run-actions">
            {isReady ? (
              <>
                <button className="button subtle saved" disabled={running || source === "recorded"} onClick={() => showRecorded(selected)}>Show recorded run</button>
                <button className="button primary" disabled={running} onClick={runComparison}>
                  <span className={running ? "running-icon" : "play-icon"} aria-hidden="true" />
                  {running ? "Running comparison…" : "Run comparison"}
                </button>
              </>
            ) : <span className="static-message">{availability === "checking" ? "Checking runner…" : <>Recorded samples · <code>make demo</code> to replay</>}</span>}
          </div>
        </section>
        {notice && <p className="notice" role="alert">{notice} {report && "The previous evidence is still shown."}</p>}

        <section className="comparison" id="comparison" tabIndex={-1} aria-label="Agent comparison" aria-busy={running}>
          <div className="result-caption">
            <span className="source-label" role="status">{source === "fresh" ? "Fresh PostgreSQL run" : "Recorded PostgreSQL run"}</span>
            {showLive && <LiveChip />}
          </div>
          {report ? (
            <>
              <RunSignals report={report} />
              <div className="results">
                <ResultCard run={report.reference} title="Reference" />
                <ResultCard run={report.candidate} title="Candidate" />
              </div>
              <ScenarioOverview selected={selected} running={running} onSelect={(scenario) => {
                if (scenario !== selected) showRecorded(scenario);
                document.getElementById("comparison")?.focus();
              }} />
              <Timeline key={report.scenario} report={report} />
              {showLive && <LiveRun />}
              <Evidence report={report} />
            </>
          ) : <p className="empty" role="status">No valid evidence is available for this scenario.</p>}
        </section>
      </main>
      <footer><span>Voice Agent Replay</span><span>Scripted caller and agent behavior · PostgreSQL evidence</span></footer>
    </>
  );
}
