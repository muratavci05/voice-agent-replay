import { mkdir } from "node:fs/promises";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { chromium, expect } from "@playwright/test";

const output = process.argv[2];
if (!output) throw new Error("Provide an output directory");
await mkdir(output, { recursive: true });

const browser = await chromium.launch({ channel: process.env.REPLAY_CHROME_CHANNEL });
const viewport = { width: 1440, height: 900 };
const context = await browser.newContext({
  viewport,
  reducedMotion: "reduce",
  recordVideo: { dir: "capture", size: viewport },
});
const start = Date.now();
const page = await context.newPage();
const video = page.video();

try {
  await page.goto("http://127.0.0.1:8765");
  await expect(page.getByRole("article", { name: "Reference result" })).toContainText("Mismatch");
  await expect(page.getByRole("button", { name: "Run comparison" })).toBeVisible();
  await page.screenshot({ path: join(output, "dashboard.png") });

  const until = (second) => page.waitForTimeout(Math.max(0, start + second * 1000 - Date.now()));
  const caption = (text) => page.evaluate((message) => {
    let node = document.getElementById("walkthrough-caption");
    if (!node) {
      node = document.createElement("aside");
      node.id = "walkthrough-caption";
      Object.assign(node.style, {
        position: "fixed", zIndex: "999", bottom: "20px", left: "50%",
        transform: "translateX(-50%)", width: "min(920px, 85vw)",
        background: "#11142b", color: "white", border: "1px solid #625891",
        borderRadius: "10px", padding: "14px 20px", textAlign: "center",
        font: "600 21px system-ui", boxShadow: "0 6px 25px #12214555",
      });
      document.body.appendChild(node);
    }
    node.textContent = message;
  }, text);

  await caption("The reference said the appointment stayed unchanged. PostgreSQL shows it moved from 09:00 to 11:00.");
  await until(8);
  await page.getByRole("button", { name: "Run comparison" }).click();
  await expect(page.getByText("Fresh PostgreSQL run")).toBeVisible();
  await page.locator("#step-commit").scrollIntoViewIfNeeded();
  await caption("In both fresh runs, PostgreSQL commits before the confirmation endpoint returns HTTP 504.");
  await until(18);
  await page.getByRole("button", { name: "Jump to first divergence" }).click();
  await expect(page.locator("#step-status")).toBeFocused();
  await caption("The candidate checks the same operation ID before answering. The status tool returns HTTP 200.");
  await until(28);
  await page.getByRole("heading", { name: "Live ElevenLabs run" }).scrollIntoViewIfNeeded();
  await expect(page.getByRole("article", { name: "Live Candidate run" })).toContainText("Verified");
  await caption("Live ElevenLabs run: the reference says nothing changed. The candidate looks up the operation first. SQL shows one update each.");
  await until(40);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.getByLabel("Scenario").selectOption("booking-code-correction");
  await caption("A late response for the old booking is ignored. Only the corrected booking SVC-1088 moves.");
  await until(47);
  await page.getByLabel("Scenario").selectOption("concurrent-retry");
  await caption("Two simultaneous requests return the same durable result. There is still just one SQL update.");
  await until(53);
  await page.getByLabel("Scenario").selectOption("post-commit-504");
  await page.getByText("Synthetic caller clips", { exact: true }).click();
  await caption("Listen to the two synthetic inputs. Reproduce the offline comparison with make demo or make test.");
  await until(60);
  // The live card must still be on the page the viewer ends on, so the walkthrough claim stays true.
  await expect(page.getByRole("region", { name: "Live ElevenLabs run" })).toBeVisible();
  await context.close();
  const saved = join(output, "voice-agent-replay.webm");
  await video.saveAs(saved);

  const playback = await browser.newPage();
  await playback.goto(pathToFileURL(saved).href);
  const media = playback.locator("video");
  await expect.poll(() => media.evaluate((element) => element.readyState)).toBeGreaterThan(0);
  const metrics = await media.evaluate(({ duration, videoWidth, videoHeight }) => ({
    duration, videoWidth, videoHeight,
  }));
  if (!Number.isFinite(metrics.duration) || metrics.duration < 58 || metrics.duration > 66 || metrics.videoWidth !== viewport.width ||
      metrics.videoHeight !== viewport.height) {
    throw new Error(`The recorded video has unexpected metadata: ${JSON.stringify(metrics)}`);
  }
  console.log(`Verified playback: ${metrics.duration.toFixed(1)} seconds at ${metrics.videoWidth}×${metrics.videoHeight}`);
  const phone = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true });
  await phone.goto("http://127.0.0.1:8765");
  await expect(phone.getByRole("article", { name: "Candidate result" })).toContainText("Verified");
  await phone.screenshot({ path: join(output, "dashboard-mobile.png"), fullPage: true });
} finally {
  await browser.close();
}
