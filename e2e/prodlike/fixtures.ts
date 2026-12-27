import { test as base, expect, Page } from "@playwright/test";

/** Stand-in for Cloudflare's api.js: renders the hidden field the form posts. Token "pass.*" is accepted. */
const TURNSTILE_STUB = `
(function () {
  var n = 0;
  window.turnstile = {
    render: function (el) {
      var input = document.createElement("input");
      input.type = "hidden"; input.name = "cf-turnstile-response";
      input.value = (localStorage.getItem("tsToken") || "pass") + ".b" + (++n);
      el.appendChild(input); return "w" + n;
    },
    reset: function (el) {
      var i = el && el.querySelector && el.querySelector("input[name=cf-turnstile-response]");
      if (i) i.value = (localStorage.getItem("tsToken") || "pass") + ".b" + (++n);
    },
  };
  if (window.renderTurnstileWidgets) window.renderTurnstileWidgets();
})();
`;

export interface Problems { console: string[]; failed: string[] }

export const test = base.extend<{ problems: Problems }>({
  problems: [async ({ page, context }, use) => {
    const problems: Problems = { console: [], failed: [] };
    await context.route("https://challenges.cloudflare.com/turnstile/v0/api.js*", (route) =>
      route.fulfill({ contentType: "application/javascript", body: TURNSTILE_STUB }),
    );
    page.on("console", (m) => {
      if (m.type() === "error") problems.console.push(m.text());
    });
    page.on("pageerror", (e) => problems.console.push(String(e)));
    page.on("requestfailed", (r) => {
      // Map tiles come from the public internet and are not part of this stack
      if (!r.url().includes("openstreetmap.org")) problems.failed.push(`${r.url()} ${r.failure()?.errorText}`);
    });
    await use(problems);
  }, { auto: true }],
});
export { expect };

/** Make the next widgets render a token the stub siteverify refuses. */
export async function refuseTurnstile(page: Page): Promise<void> {
  await page.addInitScript(() => localStorage.setItem("tsToken", "fail"));
}
