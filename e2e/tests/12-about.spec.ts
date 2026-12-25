import { test, expect } from "@playwright/test";

test("the about page is public, has one h1 and is linked from the menu and the footer", async ({ page }) => {
  const res = await page.goto("/acerca");
  expect(res?.status()).toBe(200);
  await expect(page.locator("h1")).toHaveCount(1);
  await expect(page.locator("nav a[href='/acerca']").first()).toBeVisible();
  await expect(page.locator("footer a[href='/acerca']")).toBeVisible();
});

test("the home page carries no invented date or national-network claim", async ({ page }) => {
  await page.goto("/");
  const text = await page.locator("body").innerText();
  expect(text).not.toContain("22 OCT");
  expect(text).not.toContain("Red nacional");
});
