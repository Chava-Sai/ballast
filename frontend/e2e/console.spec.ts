import { expect, test } from "@playwright/test";
import { watchErrors } from "./helpers";

const VIEWS: [string, string][] = [
  ["/ops", "Overview"],
  ["/ops/traces", "Traces"],
  ["/ops/costs", "Costs & unit economics"],
  ["/ops/slos", "Service level objectives"],
  ["/ops/prompts", "Prompts & canary rollouts"],
  ["/ops/evals", "Evaluations"],
  ["/ops/gaps", "Knowledge gaps"],
  ["/ops/control", "Decisions & chaos"],
  ["/documents", "Knowledge base"],
];

for (const [path, title] of VIEWS) {
  test(`${path} renders with live data and no console errors`, async ({ page }) => {
    const errors = watchErrors(page);
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
    await expect(page.getByText(/Simulated|Live · Groq/).first()).toBeVisible();
    await expect(page.getByText(/Can.t reach the Ballast API/)).toHaveCount(0); // API banner absent
    expect(errors).toEqual([]);
  });
}

test("trace drawer opens with a waterfall and closes", async ({ page }) => {
  await page.goto("/ops/traces");
  await page.locator("tbody tr").first().click();
  const drawer = page.getByRole("complementary", { name: "Trace detail" });
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("list", { name: "Span waterfall" })).toBeVisible();
  await expect(drawer.getByText("chat.request")).toBeVisible();
  await drawer.getByRole("button", { name: "Close" }).click();
  await expect(drawer).toHaveCount(0);
});

test("mobile navigation opens, navigates and closes with Escape", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/ops");
  await page.getByRole("button", { name: "Open navigation" }).click();
  const nav = page.getByRole("dialog", { name: "Navigation" });
  await expect(nav).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(nav).toHaveCount(0);
  await page.getByRole("button", { name: "Open navigation" }).click();
  await page.getByRole("dialog", { name: "Navigation" }).getByRole("link", { name: "Traces" }).click();
  await expect(page).toHaveURL(/\/ops\/traces$/);
});

test("knowledge base shows the quarantined injection chunk", async ({ page }) => {
  await page.goto("/documents");
  await page.getByText("vendor-portal-faq.md").click();
  await expect(page.getByText(/quarantined: .*credential_phishing/)).toBeVisible();
});
