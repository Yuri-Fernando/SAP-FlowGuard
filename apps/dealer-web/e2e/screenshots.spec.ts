import { expect, test } from "@playwright/test";

// Capturas do README, tiradas da aplicação no ar: SCREENSHOTS=1 npm run e2e -- screenshots
test.skip(!process.env.SCREENSHOTS, "só quando pedido");

const OUT = "../../docs/assets";
const VIEWS = ["overview", "orders", "integrations", "incidents", "quality", "executive"];

test("capturas das seis visões", async ({ page }) => {
  await page.goto("/portal/");
  await page.getByRole("button", { name: "Administração", exact: true }).click();
  for (const view of VIEWS) {
    await page.goto(`/portal/#${view}`);
    await expect(page.getByText("Carregando…")).toHaveCount(0);
    await expect(page.locator(".card").first()).toBeVisible();
    await page.waitForTimeout(600);
    await page.screenshot({ path: `${OUT}/portal-${view}.png`, fullPage: view !== "orders" });
  }
  await page.goto("/portal/#orders");
  await page.getByLabel("Estado do pedido").selectOption("DELIVERED");
  await page.locator("tbody button.link").first().click();
  await expect(page.locator(".timeline li").first()).toBeVisible();
  await page.screenshot({ path: `${OUT}/portal-order.png` });
});

test("captura em tema escuro e tela estreita", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/portal/");
  await page.getByRole("button", { name: "Administração", exact: true }).click();
  await expect(page.locator(".chart").first()).toBeVisible();
  await page.waitForTimeout(600);
  await page.screenshot({ path: `${OUT}/portal-dark.png` });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(400);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  await page.screenshot({ path: `${OUT}/portal-mobile.png` });
});
