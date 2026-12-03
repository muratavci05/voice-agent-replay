import { z } from "zod";
import summary from "../../docs/evidence/elevenlabs-live-summary.json";

const digest = z.string().regex(/^[a-f0-9]{64}$/);
const verdict = z.enum(["verified", "mismatch", "inconclusive"]);
const booking = z.object({
  code: z.string().min(1),
  starts_at: z.iso.datetime({ offset: true }),
  revision: z.number().int().positive(),
});
const tool = z.object({
  name: z.enum(["confirm_booking", "get_operation_status"]),
  local_http: z.number().int().min(100).max(599),
});
const side = z.object({
  agent_statement: z.string().min(1),
  verdict,
  accepted_caller_turns: z.number().int().nonnegative(),
  audio_events_received: z.number().int().nonnegative(),
  tools: z.array(tool).min(1),
  booking_updates: z.number().int().nonnegative(),
  operation_rows: z.number().int().nonnegative(),
  operation_status: z.enum(["committed", "unconfirmed"]),
});

export const liveSchema = z.object({
  verified_on: z.iso.date(),
  mode: z.literal("elevenlabs-live"),
  route: z.literal("elevenlabs-client-tools"),
  scenario: z.literal("post-commit-504"),
  outcome: z.enum(["expected_comparison", "unexpected_behavior", "inconclusive"]),
  input_pcm_sha256: z.tuple([digest, digest]),
  distinct_provider_conversations: z.boolean(),
  synthetic_booking: z.object({ before: booking, after: booking }),
  reference: side,
  candidate: side,
}).superRefine((run, ctx) => {
  if (run.synthetic_booking.before.code !== run.synthetic_booking.after.code) {
    ctx.addIssue({ code: "custom", path: ["synthetic_booking"], message: "Booking code differs" });
  }
});

export type LiveRun = z.infer<typeof liveSchema>;
export type LiveSide = z.infer<typeof side>;
export type LiveBooking = LiveRun["synthetic_booking"];

// An evidence file that fails validation is hidden instead of shown as a verified live result.
const parsed = liveSchema.safeParse(summary);
export const liveRun: LiveRun | null = parsed.success ? parsed.data : null;

export function verifiedDate(value: string) {
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(`${value}T00:00:00Z`));
}
