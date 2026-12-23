import { defineConfig } from "@playwright/test";

// Run from tests/browser after `npm run build` in studio/.
export const ANALYTIC = "http://127.0.0.1:8781/";
export const INVENTED = "http://127.0.0.1:8782/";
export const MOTION = "http://127.0.0.1:8783/";
export const SERVICE = "http://127.0.0.1:8784/";
const API = "http://127.0.0.1:8785";
const TOKEN = "browser-test-token"; // test value for a throwaway local api

export default defineConfig({
  testDir: ".",
  testMatch: "*.spec.ts",
  workers: 2,
  reporter: "list",
  use: { viewport: { width: 1440, height: 1000 }, trace: "off" },
  webServer: [
    { command: "uv run python -m reports serve --port 8781", cwd: "../..", url: ANALYTIC },
    {
      command: "uv run python -m tests.browser.invented tests/browser/.bundles/invented.json && " +
        "uv run python -m reports serve tests/browser/.bundles/invented.json --port 8782 --design tests/browser/design-record.json --patch tests/browser/patch-record.json",
      cwd: "../..",
      url: INVENTED,
    },
    {
      // A real run of Codex's motion engine, loaded the way `hs scenario` writes it.
      command: "rm -rf tests/browser/.bundles/chair && uv run hs scenario chair --output tests/browser/.bundles/chair && " +
        "uv run python -m reports serve tests/browser/.bundles/chair --port 8783",
      cwd: "../..",
      url: MOTION,
    },
    {
      command: "rm -rf tests/browser/.bundles/hs && uv run uvicorn --factory api.main:create_app --host 127.0.0.1 --port 8785",
      cwd: "../..",
      url: `${API}/docs`,
      env: { HS_PROJECT_TOKENS: JSON.stringify({ [TOKEN]: "browser-tests" }), HS_HOME: "tests/browser/.bundles/hs" },
    },
    {
      command: `uv run python -m reports serve --service ${API} --port 8784 --patch tests/browser/patch-record.json`,
      cwd: "../..",
      url: SERVICE,
      env: { HS_TOKEN: TOKEN },
    },
  ],
});
