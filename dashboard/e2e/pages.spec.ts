import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const pages = [
  "/board",
  "/best-bets",
  "/recommendations",
  "/workspace",
  "/ledger",
  "/calibration",
  "/calibration/props",
  "/providers",
  "/operations",
  "/experimental",
  "/experimental/results",
  "/experimental/weather",
  "/fantasy/models",
];

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(new Date("2026-11-15T17:00:00Z"));
});

for (const path of pages) {
  test(`${path} renders, passes axe and matches its screenshot`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    const response = await page.goto(path);
    expect(response?.status()).toBeLessThan(500);
    await page.waitForLoadState("networkidle");
    const { violations } = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(
      violations
        .filter((v) => v.impact === "serious" || v.impact === "critical")
        .map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`),
    ).toEqual([]);
    await expect(page).toHaveScreenshot(`${path.slice(1).replace(/\W+/g, "-")}.png`);
    expect(errors).toEqual([]);
  });
}
