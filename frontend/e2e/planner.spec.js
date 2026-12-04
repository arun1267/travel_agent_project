import { test, expect } from "@playwright/test";
import { randomUUID } from "node:crypto";

async function credentials(page, username = "traveller", password = "test-password-only") {
  await page.getByLabel("Username", { exact: true }).fill(username);
  await page.getByLabel("Password", { exact: true }).fill(password);
}

async function signIn(page) {
  await page.route("**/api/auth/login", route => route.fulfill({ json: { access_token: "test-token" } }));
  await page.route("**/api/cities", route => route.fulfill({ json: ["Delhi", "Goa"] }));
  await page.goto("/");
  await credentials(page);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("button", { name: /Plan Trip/ })).toBeVisible();
}

test("login rejection leaves the form available", async ({ page }) => {
  await page.route("**/api/auth/login", route => route.fulfill({
    status: 401, json: { detail: "Invalid username or password." },
  }));
  await page.goto("/");
  await credentials(page);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Invalid username or password.");
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeEnabled();
});

test("trip form enforces route and traveller boundaries before searching", async ({ page }) => {
  await signIn(page);
  let searches = 0;
  await page.route("**/api/chat", route => { searches++; return route.abort(); });
  await page.getByLabel("From", { exact: true }).fill("Delhi");
  await page.getByLabel("To", { exact: true }).fill("delhi");
  for (let i = 0; i < 3; i++) await page.getByLabel("Fewer travellers").click();
  await expect(page.locator(".stepper strong")).toHaveText("1");
  for (let i = 0; i < 10; i++) await page.getByLabel("More travellers").click();
  await expect(page.locator(".stepper strong")).toHaveText("9");
  await page.getByRole("button", { name: /Plan Trip/ }).click();
  await expect(page.getByText("Destination must differ from the origin")).toBeVisible();
  expect(searches).toBe(0);
});

test("a partial plan retains attractions and handles an expired follow-up", async ({ page }) => {
  await signIn(page);
  await page.route("**/api/chat", async route => {
    const request = route.request();
    expect(request.headers().authorization).toBe("Bearer test-token");
    if (request.postDataJSON().session_id === "goa-session") {
      return route.fulfill({ status: 401, json: { detail: "Expired" } });
    }
    expect(request.postDataJSON().trip).toMatchObject({ source: "Delhi", destination: "Goa" });
    return route.fulfill({ json: {
      answer: "Hotel search unavailable.", outcome: "partial", session_id: "goa-session",
      results: { hotels: null, attractions: { destination: "Goa", attractions: [{ name: "Fort Aguada" }] } },
      itinerary: [{ day: 1, activities: ["Visit the fort"] }], notices: [], budget: null,
    } });
  });
  await page.getByLabel("From", { exact: true }).fill("Delhi");
  await page.getByLabel("To", { exact: true }).fill("Goa");
  await page.getByRole("button", { name: /Plan Trip/ }).click();
  await expect(page.getByText("Visit the fort", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: /Hotels/ }).click();
  await expect(page.getByText("Hotels are temporarily unavailable.")).toBeVisible();
  await page.getByRole("button", { name: /Places to Visit/ }).click();
  await expect(page.getByRole("heading", { name: "Fort Aguada" })).toBeVisible();
  await page.getByRole("button", { name: "Ask about this place" }).click();
  await expect(page.getByRole("alert")).toHaveText("Your sign-in expired. Sign in again to continue.");
});

test("real account can register, sign in and sign out", async ({ page }) => {
  test.skip(process.env.PLAYWRIGHT_LIVE_API !== "1", "Requires a disposable account database and FastAPI");
  const username = "test_" + randomUUID().replaceAll("-", "");
  const password = randomUUID();
  await page.goto("/");
  await page.getByRole("button", { name: "Create an account" }).click();
  await credentials(page, username, password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Sign up", exact: true }).click();
  await expect(page.getByRole("status")).toHaveText("Account created. Sign in to continue.");
  await credentials(page, username, password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("button", { name: /Plan Trip/ })).toBeVisible();
  const logout = page.waitForResponse(response => response.url().endsWith("/api/auth/logout"));
  await page.getByRole("button", { name: /sign out/i }).click();
  expect((await logout).status()).toBe(204);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});
