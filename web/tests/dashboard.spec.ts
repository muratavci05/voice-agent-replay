import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

const evidence = JSON.parse(readFileSync(new URL("../../docs/evidence/comparisons.json", import.meta.url), "utf8"));

test("displays the independently recorded contradiction and keyboard-accessible timeline", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to comparison" })).toBeFocused();
  await expect(page.getByRole("heading", { name: "The booking changed. One agent said it didn’t." })).toBeVisible();
  const reference = page.getByRole("article", { name: "Reference result" });
  const candidate = page.getByRole("article", { name: "Candidate result" });
  const signals = page.getByRole("complementary", { name: "Run summary" });
  await expect(signals).toContainText("1 SQL update per run");
  await expect(signals).toContainText("HTTP 504 in both runs");
  await expect(signals).toContainText("HTTP 200 · committed");
  await expect(reference).toContainText("Your appointment wasn't changed.");
  await expect(reference).toContainText("Mismatch");
  await expect(reference).toContainText(/1\s*SQL update/);
  await expect(candidate).toContainText("Your appointment was moved to 11:00 UTC.");
  await expect(candidate).toContainText("Verified");
  await expect(reference.getByText("Answered without a status check")).toBeInViewport();
  await expect(candidate.getByText("Checked the operation status")).toBeInViewport();
  await expect(candidate.getByText("HTTP 200", { exact: true })).toBeInViewport();
  await page.getByRole("button", { name: "Jump to first divergence" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.locator("#step-status")).toBeFocused();
  await expect(page.locator("#step-status")).toContainText("Operation status requested");
  await expect(page.locator("#step-status")).toContainText("HTTP 200");
  const filter = page.getByRole("button", { name: "Differences only" });
  await filter.click();
  await expect(filter).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#step-confirm")).toHaveCount(0);
  await expect(page.locator("#step-status")).toBeVisible();
  await filter.click();
  await expect(page.locator("#step-confirm")).toBeVisible();
  await page.getByText("Inspect the recorded values").click();
  await expect(page.getByText("Shared fixture SHA-256")).toBeVisible();
  const liveEvidence = page.getByRole("link", { name: "Download verified ElevenLabs run" });
  await expect(liveEvidence).toBeVisible();
  expect(await liveEvidence.evaluate(async (link: HTMLAnchorElement) => {
    const report = await (await fetch(link.href)).json();
    return [report.mode, report.outcome, report.reference.booking_updates, report.candidate.booking_updates];
  })).toEqual(["elevenlabs-live", "expected_comparison", 1, 1]);
});

test("renders mobile, correction, and inconclusive evidence without layout overflow", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  const select = page.getByRole("combobox", { name: "Scenario", exact: true });
  await select.selectOption("booking-code-correction");
  await expect(page.getByRole("article", { name: "Candidate result" })).toContainText("SVC-1088");
  await expect(page.getByText("Old approval rejected").first()).toBeVisible();
  await select.selectOption("pre-commit-504");
  const candidate = page.getByRole("article", { name: "Candidate result" });
  await expect(candidate).toContainText("Inconclusive");
  await expect(candidate).toContainText("No commit observed");
  await expect(candidate.getByText("HTTP 202", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "HTTP 504 before the write" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});

test("shows all four recorded results and opens the selected comparison", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  const overview = page.getByRole("region", { name: "Scenario overview" });
  await expect(overview).toContainText("Recorded PostgreSQL results");
  const cards = overview.getByRole("button");
  await expect(cards).toHaveCount(4);
  await expect(overview.locator(".scenario-metric strong")).toHaveText(["1", "1", "1", "0"]);
  await expect(cards.first()).toHaveAttribute("aria-current", "true");
  const last = overview.getByRole("button", { name: /HTTP 504 before the write/ });
  await expect(last).toContainText("Candidate inconclusive");
  await last.focus();
  await page.keyboard.press("Enter");
  await expect(last).toHaveAttribute("aria-current", "true");
  await expect(page.getByRole("combobox", { name: "Scenario", exact: true })).toHaveValue("pre-commit-504");
  await expect(page.getByRole("region", { name: "Agent comparison" })).toBeFocused();
  await expect(page.getByRole("article", { name: "Candidate result" })).toContainText("No commit observed");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});

test("validates fresh reports and preserves the prior evidence on incomplete responses", async ({ page }) => {
  await page.route("**/api/health", (route) => route.fulfill({ json: { local_replay: true } }));
  let valid = false;
  await page.route("**/api/compare", async (route) => {
    expect(route.request().postDataJSON()).toEqual({ scenario: "post-commit-504" });
    await route.fulfill({ json: valid ? evidence[0] : { mode: "offline-fixture" } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Run comparison" }).click();
  await expect(page.getByRole("alert")).toContainText("incomplete or unexpected evidence");
  await expect(page.getByRole("article", { name: "Reference result" })).toBeVisible();
  valid = true;
  await page.getByRole("button", { name: "Run comparison" }).click();
  await expect(page.getByText("Fresh PostgreSQL run")).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.getByRole("button", { name: "Show recorded run" }).click();
  await expect(page.getByText("Recorded PostgreSQL run")).toBeVisible();
});

test("shows the recorded live ElevenLabs run with its own source label", async ({ page }) => {
  await page.goto("/");
  const chip = page.getByRole("link", { name: "Live ElevenLabs run · 3 December 2026" });
  await expect(chip).toBeVisible();
  const live = page.getByRole("region", { name: "Live ElevenLabs run" });
  await chip.click();
  await expect(live).toBeInViewport();
  await expect(live).toContainText("elevenlabs-live");
  await expect(live).toContainText("The agent versions were not recorded for this run.");
  const reference = live.getByRole("article", { name: "Live Reference run" });
  const candidate = live.getByRole("article", { name: "Live Candidate run" });
  await expect(reference).toContainText("Your appointment wasn't changed.");
  await expect(reference).toContainText("Mismatch");
  await expect(reference).toContainText(/1\s*SQL update/);
  const referenceCalls = reference.getByRole("list", { name: "Reference tool calls" }).getByRole("listitem");
  await expect(referenceCalls).toHaveCount(1);
  await expect(referenceCalls.first()).toContainText("confirm_booking");
  await expect(referenceCalls.first()).toContainText("HTTP 504");
  await expect(candidate).toContainText("Your appointment was moved to 11:00 UTC.");
  await expect(candidate).toContainText("Verified");
  await expect(candidate).toContainText(/1\s*SQL update/);
  const candidateCalls = candidate.getByRole("list", { name: "Candidate tool calls" }).getByRole("listitem");
  await expect(candidateCalls).toHaveCount(2);
  await expect(candidateCalls.nth(1)).toContainText("get_operation_status");
  await expect(candidateCalls.nth(1)).toContainText("HTTP 200");
  await expect(live.getByRole("link", { name: "Download verified ElevenLabs run" })).toBeVisible();
  await live.getByText("Inspect the live values").click();
  await expect(live).toContainText("31a4a11c35010ef12401324143663a3c1984b3d257497cf9a75925ea82d38971");
});

test("hides the live run for scenarios it did not record and fits a phone screen", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByRole("region", { name: "Live ElevenLabs run" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await page.getByRole("combobox", { name: "Scenario", exact: true }).selectOption("concurrent-retry");
  await expect(page.getByRole("region", { name: "Live ElevenLabs run" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: /Live ElevenLabs run/ })).toHaveCount(0);
});

test("the bundled caller clips are available and decode as playable audio", async ({ page }) => {
  await page.goto("/");
  await page.getByText("Synthetic caller clips", { exact: true }).click();
  for (const [title, minimum] of [["Booking request", 6], ["Caller approval", 3]] as const) {
    const clip = page.locator(`audio[aria-label="${title}"]`);
    await expect(clip).toBeVisible();
    await clip.evaluate((element: HTMLAudioElement) => { element.preload = "metadata"; element.load(); });
    await expect.poll(() => clip.evaluate((element: HTMLAudioElement) => element.duration)).toBeGreaterThan(minimum);
  }
});
