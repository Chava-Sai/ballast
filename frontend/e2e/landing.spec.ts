import { expect, test, type Page } from "@playwright/test";
import { horizontalOverflow, watchErrors } from "./helpers";

const boardLinks = (page: Page) => page.locator('figure a[href^="/ops/traces#"]');

async function webglAvailable(page: Page): Promise<boolean> {
  return page.evaluate(() => {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") ?? c.getContext("webgl"));
  });
}

test("hero, diagrams, guide, live board, features, results, cost and FAQ render without errors", async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: /Self-healing reliability for LLM apps/ })).toBeVisible();
  await expect(page.getByRole("img", { name: /Requests flow from your app into the Ballast gateway/ })).toBeVisible();
  await expect(page.getByRole("list", { name: "Built with" })).toContainText("OpenTelemetry");
  // diagrams: the nine-stage request flow, the five-stage control loop, the six-layer architecture
  await expect(page.getByRole("group", { name: /Request pipeline/ }).getByRole("button")).toHaveCount(9);
  await expect(page.getByRole("group", { name: /The control loop/ }).getByRole("button")).toHaveCount(5);
  await expect(page.locator("#architecture li.rounded-full")).not.toHaveCount(0);
  // how-to guide: four tabs, each an annotated screenshot with numbered callouts and a matching legend
  await expect(page.getByRole("tablist", { name: "Guide steps" }).getByRole("tab")).toHaveCount(4);
  const panel = page.getByRole("tabpanel");
  await expect(panel.getByRole("button", { name: /^1: Your question/ })).toBeAttached();
  await expect(panel.locator("ol > li")).toHaveCount(5);
  // the board's real-text rows exist in every mode (they are the 3D board's accessible twin)
  await expect(boardLinks(page).first()).toBeAttached();
  await expect(page.locator("#features h3")).toHaveCount(6);
  await expect(page.locator("#results dd").first()).toBeVisible();
  await expect(page.locator("#cost tbody tr")).toHaveCount(5);
  await expect(page.locator("#cost")).toContainText("~$0.07");
  await expect(page.locator("#faq details")).toHaveCount(6);
  expect(errors).toEqual([]);
});

test("selecting a pipeline stage shows that stage's trace attributes", async ({ page }) => {
  await page.goto("/");
  const flow = page.getByRole("group", { name: /Request pipeline/ });
  await flow.scrollIntoViewIfNeeded();
  await flow.getByRole("button", { name: /^Verify/ }).click();
  await expect(flow.getByRole("button", { name: /^Verify/ })).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#flow")).toContainText("eval.score");
  await flow.getByRole("button", { name: /^Retrieve/ }).press("Enter");
  await expect(page.locator("#flow")).toContainText("rerank");
});

test("after a cold start the pipeline shows a real recorded request, labelled as such", async ({ page }) => {
  // an empty demo: the API is up but has traced nothing yet
  await page.route(/\/api\/ops\/traces\?/, (route) => route.fulfill({ json: { items: [], total: 0 } }));
  await page.goto("/");
  const flow = page.locator("#flow");
  await expect(flow).toContainText("Recorded on the live demo");
  await expect(flow).toContainText("(recorded)");
  // stage times come from the recording, not placeholders
  await expect(page.getByRole("group", { name: /Request pipeline/ }).getByRole("button", { name: /^Generate \d/ })).toBeVisible();
});

test("deploy skew: an older API shows 'backend updating' until versions match", async ({ page }) => {
  await page.route(/\/version$/, (route) => route.fulfill({ status: 404, json: { detail: "Not Found" } }));
  await page.goto("/");
  await expect(page.getByRole("status").filter({ hasText: "Live demo" })).toContainText("backend updating");
  await page.goto("/ops");
  await expect(page.getByText("Backend updating…")).toBeVisible();
  await page.unroute(/\/version$/);
  await page.goto("/");
  await expect(page.getByRole("status").filter({ hasText: "Live demo" })).not.toContainText("updating");
});

test("a slow cold start explains itself instead of sitting on 'connecting'", async ({ page }) => {
  // hold the board's first data for 5 s, as Cloud Run does while it starts an instance
  await page.route(/\/api\/ops\/traces\?limit=7/, async (route) => {
    await new Promise((r) => setTimeout(r, 5000));
    await route.continue();
  });
  await page.goto("/");
  const pill = page.getByRole("status").filter({ hasText: "Live demo" });
  await expect(pill).toContainText("connecting");
  await expect(pill).toContainText("waking the server", { timeout: 4000 });
  await expect(pill).toContainText("traced", { timeout: 15000 });
});

test("the control-loop flywheel explains each stage", async ({ page }) => {
  await page.goto("/");
  const loop = page.getByRole("group", { name: /The control loop/ });
  await loop.scrollIntoViewIfNeeded();
  await loop.getByRole("button", { name: "Decide" }).click();
  await expect(page.locator("#loop")).toContainText("burn rates");
  await loop.getByRole("button", { name: "Act" }).focus();
  await expect(page.locator("#loop")).toContainText("Roll back a bad prompt");
});

test("desktop gets the 3D split-flap board when WebGL is available", async ({ page }) => {
  await page.goto("/");
  if (!(await webglAvailable(page))) {
    await expect(boardLinks(page).first()).toBeVisible();
    test.info().annotations.push({ type: "note", description: "no WebGL: HTML board shown instead" });
    return;
  }
  const stage = page.getByTestId("board-3d");
  await expect(stage.locator("canvas")).toBeVisible();
  await expect(stage).toHaveCSS("opacity", "1");
  // the stage is sized to the board's aspect ratio before three.js loads: no layout jump
  const box = (await stage.boundingBox())!;
  expect(box.width / box.height).toBeGreaterThan(2.6);
  expect(box.width / box.height).toBeLessThan(3.3);
});

test("clicking a row on the 3D board opens its trace", async ({ page }) => {
  await page.goto("/");
  test.skip(!(await webglAvailable(page)), "needs WebGL");
  const stage = page.getByTestId("board-3d");
  await stage.scrollIntoViewIfNeeded();
  await expect(stage).toHaveCSS("opacity", "1");
  await expect(boardLinks(page).first()).toBeAttached();
  await page.waitForTimeout(400); // let the board settle after scrolling (rows animate in)
  const box = (await stage.boundingBox())!;
  // first row, question column (row 1 sits ~20% down the housing)
  await page.mouse.move(box.x + box.width * 0.4, box.y + box.height * 0.21);
  await page.mouse.click(box.x + box.width * 0.4, box.y + box.height * 0.21);
  await expect(page).toHaveURL(/\/ops\/traces#[0-9a-f]+$/);
});

test("phones and reduced motion get the HTML flap board, not WebGL", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(boardLinks(page).first()).toBeVisible();
  await expect(page.getByTestId("board-3d")).toHaveCount(0);

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expect(boardLinks(page).first()).toBeVisible();
  await expect(page.getByTestId("board-3d")).toHaveCount(0);
  const name = await page.locator(".rise-in").first().evaluate((el) => getComputedStyle(el).animationName);
  expect(name).toBe("fade-in");
});

test("hold board pauses live updates", async ({ page }) => {
  await page.goto("/");
  const hold = page.getByRole("button", { name: "Hold board" });
  await hold.click();
  await expect(page.getByRole("button", { name: "Resume board" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("Board held")).toBeVisible();
  await page.getByRole("button", { name: "Resume board" }).click();
  await expect(page.getByRole("button", { name: "Hold board" })).toHaveAttribute("aria-pressed", "false");
});

test("a request sent from the kiosk departs onto the board", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "What is the home office stipend for remote employees?" }).click();
  await expect(page.getByRole("link", { name: "Open its trace" })).toBeVisible();
  await expect(boardLinks(page).first()).toContainText(/home office stipend/i);
});

test("guide tabs switch screens, and callouts and notes highlight each other", async ({ page }) => {
  await page.goto("/");
  const tabs = page.getByRole("tablist", { name: "Guide steps" });
  await tabs.scrollIntoViewIfNeeded();
  await tabs.getByRole("tab", { name: /Trace/ }).click();
  await expect(tabs.getByRole("tab", { name: /Trace/ })).toHaveAttribute("aria-selected", "true");
  const panel = page.getByRole("tabpanel");
  await expect(panel.getByRole("img", { name: /trace waterfall/ })).toBeVisible();
  const marker = panel.getByRole("button", { name: /^3: The model call/ });
  await panel.locator("ol > li").nth(2).hover();
  await expect(marker).toHaveClass(/scale-125/);
  await marker.hover();
  await expect(panel.locator("ol > li").nth(2)).toHaveClass(/bg-white/);
  await tabs.getByRole("tab", { name: /Break it/ }).click();
  await expect(panel.getByRole("img", { name: /decision log/ })).toBeVisible();
});

test("FAQ answers open and close", async ({ page }) => {
  await page.goto("/");
  const item = page.locator("#faq details").first();
  await item.locator("summary").click();
  await expect(item).toHaveAttribute("open", "");
  await expect(item).toContainText("simulator");
});

test("effects: sunset scroll, flashlight, ripple and data pulses, all off under reduced motion", async ({ page }) => {
  await page.goto("/");
  // sunset scroll: the background glow is driven by the page's scroll position
  const timeline = await page.locator(".sunset").evaluate((el) => getComputedStyle(el).getPropertyValue("animation-timeline"));
  expect(timeline).toMatch(/^scroll\(root/);
  // 3D card zoom: the guide screenshot tilts flat as it scrolls into view
  expect(await page.locator(".zoom-card").evaluate((el) => getComputedStyle(el).getPropertyValue("animation-timeline"))).toBe("view()");
  // data pulses move along the hero connectors
  await expect(page.locator("svg animateMotion").first()).toBeAttached();
  // flashlight: the light follows the pointer across the feature grid
  const grid = page.locator("#features .flashlight");
  await grid.scrollIntoViewIfNeeded();
  const box = (await grid.boundingBox())!;
  await page.mouse.move(box.x + 120, box.y + 80);
  await expect.poll(() => grid.evaluate((el) => el.style.getPropertyValue("--x"))).toMatch(/px$/);
  // pond ripple on the primary action
  const cta = page.locator("main section").first().getByRole("link", { name: /Open the control room/ });
  await cta.dispatchEvent("pointerdown", { clientX: 10, clientY: 10 });
  await expect(cta.locator(".ripple")).toHaveCount(1);

  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.reload();
  expect(await page.locator(".sunset").evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
  expect(await page.locator(".flow-dash").first().evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
  expect(await page.locator(".zoom-card").evaluate((el) => getComputedStyle(el).animationName)).not.toBe("card-zoom");
  await expect(page.locator("svg animateMotion")).toHaveCount(0);
});

test("primary CTA opens the control room", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Open the control room" }).first().click();
  await expect(page).toHaveURL(/\/ops$/);
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
});

for (const width of [1440, 1024, 768, 390]) {
  test(`no horizontal overflow at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    for (const path of ["/", "/chat", "/ops", "/ops/traces", "/ops/costs"]) {
      await page.goto(path);
      await page.waitForLoadState("networkidle").catch(() => undefined);
      expect(await horizontalOverflow(page), `${path} overflows at ${width}px`).toBeLessThanOrEqual(0);
    }
  });
}
