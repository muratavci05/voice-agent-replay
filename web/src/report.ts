import { z } from "zod";
import captured from "../../docs/evidence/comparisons.json";
import fixtures from "../../scenarios/fixtures.json";

const scenario = z.enum([
  "post-commit-504",
  "booking-code-correction",
  "concurrent-retry",
  "pre-commit-504",
]);
const timestamp = z.iso.datetime({ offset: true });
const event = z.object({
  sequence: z.number().int().positive(),
  step: z.string().regex(/^[a-z_]+$/),
  layer: z.enum(["caller", "agent", "tool", "database"]),
  title: z.string(),
  detail: z.string(),
  http_status: z.number().int().min(100).max(599).nullable(),
});
const booking = z.object({
  code: z.string(),
  starts_at: timestamp,
  revision: z.number().int().positive(),
});
const operation = z.object({
  status: z.literal("committed"),
  operation_id: z.uuid(),
  booking_code: z.string(),
  previous_start_at: timestamp,
  new_start_at: timestamp,
  booking_revision: z.number().int().positive(),
});
const run = z.object({
  run_id: z.uuid(),
  operation_id: z.uuid(),
  configuration: z.string(),
  claim: z.enum(["changed", "unchanged", "unconfirmed"]),
  said: z.string().min(1),
  verdict: z.enum(["verified", "mismatch", "inconclusive"]),
  reason: z.string(),
  evidence: z.object({
    postgres: z.string().min(1),
    before: z.array(booking),
    after: z.array(booking),
    booking_updates: z.number().int().nonnegative(),
    operation_rows: z.number().int().nonnegative(),
    operation: operation.nullable(),
  }),
  events: z.array(event).min(1),
});

export const reportSchema = z.object({
  schema_version: z.literal(1),
  mode: z.literal("offline-fixture"),
  scenario,
  fixture: z.object({
    version: z.number().int().positive(),
    title: z.string(),
    description: z.string(),
    caller: z.array(z.string()),
  }),
  input_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  first_difference: event.shape.step.nullable(),
  reference: run,
  candidate: run,
}).superRefine((report, ctx) => {
  for (const [name, side] of [["reference", report.reference], ["candidate", report.candidate]] as const) {
    if (new Set(side.events.map(({ step }) => step)).size !== side.events.length ||
        side.events.some(({ sequence }, index) => sequence !== index + 1)) {
      ctx.addIssue({ code: "custom", path: [name, "events"], message: "Invalid event sequence" });
    }
    if (side.evidence.operation && side.evidence.operation.operation_id !== side.operation_id) {
      ctx.addIssue({ code: "custom", path: [name, "evidence"], message: "Operation ID differs" });
    }
  }
  if (report.reference.run_id === report.candidate.run_id ||
      report.reference.operation_id === report.candidate.operation_id) {
    ctx.addIssue({ code: "custom", message: "Runs must be isolated" });
  }
});

export type ScenarioId = z.infer<typeof scenario>;
export type Report = z.infer<typeof reportSchema>;
export type Run = z.infer<typeof run>;
export type TraceEvent = z.infer<typeof event>;

export const scenarioIds = scenario.options;
export const defaultScenario = scenarioIds[0];
export const descriptions = fixtures;

const samples = new Map<ScenarioId, Report>();
for (const item of captured) {
  const parsed = reportSchema.safeParse(item);
  if (parsed.success) samples.set(parsed.data.scenario, parsed.data);
}
export const sampleFor = (id: ScenarioId) => samples.get(id) ?? null;

export function timeUtc(value: string) {
  return new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  }).format(new Date(value));
}
