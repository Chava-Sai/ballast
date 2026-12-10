import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

/*
 * Automated accessibility audit (axe-core, WCAG 2.1 A/AA) on every page.
 * Fails on any serious or critical violation; minor and moderate ones are printed for review.
 */

const PAGES = [
  "/",
  "/chat",
  "/documents",
  "/ops",
  "/ops/traces",
  "/ops/costs",
  "/ops/slos",
  "/ops/prompts",
  "/ops/evals",
  "/ops/gaps",
  "/ops/control",
];

for (const path of PAGES) {
  test(`${path} has no serious accessibility violations`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" }); // audit the settled state, not mid-animation
    await page.goto(path);
    await page.waitForLoadState("networkidle").catch(() => undefined);
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      // the 3D canvas is aria-hidden decoration; its real-text twin is audited instead
      .exclude("[data-testid=board-3d]")
      .analyze();
    const blocking = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    for (const v of results.violations) {
      console.log(`${path} [${v.impact}] ${v.id}: ${v.help} (${v.nodes.length}) e.g. ${v.nodes[0]?.target.join(" ")}`);
    }
    expect(blocking.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(" | ")}`)).toEqual([]);
  });
}
