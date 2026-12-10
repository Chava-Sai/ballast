import { expect, test, type Page } from "@playwright/test";
import { horizontalOverflow, watchErrors } from "./helpers";

const boardLinks = (page: Page) => page.locator('figure a[href^="/ops/traces#"]');

async function webglAvailable(page: Page): Promise<boolean> {
  return page.evaluate(() => {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") ?? c.getContext("webgl"));
  });
}

test("hero, guide, live board, features, results, cost and FAQ render without errors", async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: /Self-healing reliability for LLM apps/ })).toBeVisible();
  await expect(page.getByRole("img", { name: /Ballast control room/ })).toBeVisible();
  await expect(page.getByRole("list", { name: "Built with" })).toContainText("OpenTelemetry");
  // how-to guide: four steps, each an annotated screenshot with numbered callouts and a matching legend
  await expect(page.locator("#guide article")).toHaveCount(4);
  const first = page.locator("#guide article").first();
  await expect(first.getByRole("button", { name: /^1: Your question/ })).toBeAttached();
  await expect(first.locator("ol > li")).toHaveCount(5);
  // the board's real-text rows exist in every mode (they are the 3D board's accessible twin)
  await expect(boardLinks(page).first()).toBeAttached();
  await expect(page.locator("#features h3")).toHaveCount(6);
  await expect(page.locator("#results dd").first()).toBeVisible();
  await expect(page.locator("#cost tbody tr")).toHaveCount(5);
  await expect(page.locator("#cost")).toContainText("~$0.01");
  await expect(page.locator("#faq details")).toHaveCount(6);
  expect(errors).toEqual([]);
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

test("guide callouts and their notes highlight each other", async ({ page }) => {
  await page.goto("/");
  const step = page.locator("#step-trace");
  await step.scrollIntoViewIfNeeded();
  const marker = step.getByRole("button", { name: /^3: The model call/ });
  await step.locator("ol > li").nth(2).hover();
  await expect(marker).toHaveClass(/scale-125/);
  await marker.hover();
  await expect(step.locator("ol > li").nth(2)).toHaveClass(/bg-surface/);
});

test("the pinned step list follows the step you are reading", async ({ page }) => {
  await page.goto("/");
  await page.locator("#step-heal").scrollIntoViewIfNeeded();
  await page.mouse.wheel(0, 200);
  await expect(page.getByRole("link", { name: /Break it on purpose/ })).toHaveClass(/bg-surface/);
});

test("FAQ answers open and close", async ({ page }) => {
  await page.goto("/");
  const item = page.locator("#faq details").first();
  await item.locator("summary").click();
  await expect(item).toHaveAttribute("open", "");
  await expect(item).toContainText("simulator");
});

test("scroll effects are scroll-driven and switch off under reduced motion", async ({ page }) => {
  await page.goto("/");
  const timeline = await page.locator(".zoom-card").evaluate((el) => getComputedStyle(el).getPropertyValue("animation-timeline"));
  expect(timeline).toBe("view()");
  await page.emulateMedia({ reducedMotion: "reduce" });
  const name = await page.locator(".zoom-card").evaluate((el) => getComputedStyle(el).animationName);
  expect(name).toBe("none");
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
