import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { formatValue, ownSearch, shownText, simulatedRun } from "../../studio/src/logic";
import { paced, poseAt } from "../../studio/src/motion";
import { carried, gripRest, skeleton, solve } from "../../studio/src/retarget";
import { placeDecorations } from "../../studio/src/set";
import {
  bestDesign, caption, changeFromToday, crowdSeats, hint, incomplete, managedCount, plainName, qualifies, stateKey, stateOf, stateShort, stillUnsure,
  stuckAt, why, withWhat,
} from "../../studio/src/words";
import { ANALYTIC, INVENTED, MOTION, SERVICE } from "./playwright.config";

const ROOT = join(import.meta.dirname, "..", "..");
const expected = JSON.parse(readFileSync(join(ROOT, "docs/human-sim/expected.json"), "utf8"));

let problems: string[];
test.beforeEach(({ page }) => {
  problems = [];
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
});
test.afterEach(() => expect(problems).toEqual([]));

async function open(page: Page, url: string) {
  await page.goto(url);
  await expect(page.locator("body[data-ready]")).toBeAttached();
}
const design = (page: Page, name: string) => page.getByRole("radio", { name: new RegExp(`^${name}( ↻ stale)?$`) }).check();
const body = (page: Page, name: RegExp) => page.getByRole("radio", { name }).check();
const inspector = (page: Page) => page.locator("#inspector");
const checkRow = (page: Page, name: string) => page.locator("#checks-table tbody tr", { hasText: name });

/** Pixels in the 3D view that differ from the empty background. */
async function drawn(page: Page, host = "#view3d") {
  return page.locator(`${host} canvas`).evaluate((canvas: HTMLCanvasElement) => {
    const copy = document.createElement("canvas");
    [copy.width, copy.height] = [canvas.width, canvas.height];
    const context = copy.getContext("2d")!;
    context.drawImage(canvas, 0, 0);
    const data = context.getImageData(0, 0, copy.width, copy.height).data;
    let count = 0;
    for (let i = 0; i < data.length; i += 4) {
      if (Math.abs(data[i] - data[0]) + Math.abs(data[i + 1] - data[1]) + Math.abs(data[i + 2] - data[2]) > 12) count++;
    }
    return count;
  });
}

/** Number of pixels that differ between two screenshots of the same element. */
async function differing(page: Page, a: Buffer, b: Buffer) {
  return page.evaluate(async ([first, second]) => {
    const pixels = async (data: string) => {
      const image = new Image();
      image.src = `data:image/png;base64,${data}`;
      await image.decode();
      const canvas = document.createElement("canvas");
      [canvas.width, canvas.height] = [image.width, image.height];
      canvas.getContext("2d")!.drawImage(image, 0, 0);
      return canvas.getContext("2d")!.getImageData(0, 0, image.width, image.height).data;
    };
    const [x, y] = [await pixels(first), await pixels(second)];
    let count = 0;
    for (let i = 0; i < x.length; i += 4) {
      if (Math.abs(x[i] - y[i]) + Math.abs(x[i + 1] - y[i + 1]) + Math.abs(x[i + 2] - y[i + 2]) > 12) count++;
    }
    return count;
  }, [a.toString("base64"), b.toString("base64")] as const);
}

test.describe("kitchen diagnostic from the engine", () => {
  test.beforeEach(({ page }) => open(page, ANALYTIC));

  test("says the input is constructed and the result provisional", async ({ page }) => {
    await expect(page.locator("#header")).toContainText("FIXTURE · Constructed example");
    await expect(page.locator("#header")).toContainText("No person was measured");
    await expect(page.locator("#header")).toContainText("PROVISIONAL");
    await expect(inspector(page)).toContainText("provisional");
  });

  test("shows the stored shortfall, arm length and reason for the base design", async ({ page }) => {
    await expect(inspector(page)).toContainText(`Shortfall ${Math.abs(expected.base.outer_margin_mm).toFixed(2)} mm`);
    await expect(inspector(page)).toContainText("650.00 mm");
    await expect(inspector(page)).toContainText("farther than the straight arm");
    await expect(checkRow(page, "reach")).toContainText("✕ fail");
    await expect(checkRow(page, "sight")).toContainText("✓ pass");
  });

  test("every design matches expected.json", async ({ page }) => {
    const names: Record<string, string> = { base: "Base", lower: "Shelf 150 mm lower",
      forward: "Target 100 mm closer", screen: "Shelf 150 mm lower, with screen" };
    for (const [id, row] of Object.entries<any>(expected)) {
      await design(page, names[id]);
      await expect(checkRow(page, "reach")).toContainText(row.reach);
      await expect(checkRow(page, "reach")).toContainText(`${row.outer_margin_mm.toFixed(2)} mm`);
      await expect(checkRow(page, "sight")).toContainText(row.sight);
      if (row.flexion_deg) await expect(page.locator("#posture")).toContainText(`${row.flexion_deg.toFixed(2)}°`);
      else await expect(page.locator("#posture")).toHaveCount(0);
    }
  });

  test("a number leads to the check that produced it", async ({ page }) => {
    await design(page, "Shelf 150 mm lower");
    await page.getByRole("button", { name: /66\.90 mm, from check lower\.reach/ }).click();
    const detail = page.locator("#check-detail");
    await expect(detail).toContainText("lower.reach");
    await expect(detail).toContainText("engine.motion.diagnostic");
    await expect(detail).toContainText(/Evidence[0-9a-f]{64}/);
  });

  test("shows who gained reach and who lost visibility", async ({ page }) => {
    await page.getByLabel("Candidate").selectOption("screen");
    const summary = page.locator("#summary-table");
    await expect(summary.getByRole("button", { name: "1 of 1 bodies, provisional reach: now pass" })).toBeEnabled();
    await expect(summary.getByRole("button", { name: "1 of 1 bodies, provisional sight: no longer pass" })).toBeEnabled();
    await expect(page.locator("#recommendation")).toContainText("the optimizer abstains");
    await expect(page.locator("#compare")).toContainText("runtime.execution.compare");
  });

  test("draws the scene and keeps the camera across designs", async ({ page }) => {
    expect(await drawn(page)).toBeGreaterThan(1000);
    expect(await drawn(page, "#viewplan")).toBeGreaterThan(1000);
    await page.getByRole("button", { name: "Side", exact: true }).click();
    const base = await page.locator("#view3d canvas").screenshot();
    await design(page, "Shelf 150 mm lower");
    const lower = await page.locator("#view3d canvas").screenshot();
    expect(await differing(page, base, lower)).toBeGreaterThan(1000);
    await design(page, "Base");
    // Same camera, same scene. A few edge pixels may differ with transparent draw order.
    expect(await differing(page, base, await page.locator("#view3d canvas").screenshot())).toBeLessThan(100);
    await expect(page.getByRole("button", { name: "Side", exact: true })).toHaveAttribute("aria-pressed", "true");
  });

  test("an edit marks results stale until it is undone", async ({ page }) => {
    await page.locator("#authoring > summary").click();
    const delta = page.getByLabel("lower shelf.top_y change in millimetres");
    await expect(delta).toHaveValue("-150");
    await delta.fill("-120");
    await delta.press("Tab");
    await expect(page.locator("#header")).toContainText("STALE");
    await design(page, "Shelf 150 mm lower");
    await expect(checkRow(page, "reach")).toContainText("stale");
    await expect(page.locator("#compare")).toContainText("A rerun is needed");
    await page.getByRole("button", { name: "Reset draft" }).click();
    await expect(page.locator("#header")).not.toContainText("STALE");
    await expect(checkRow(page, "reach")).toContainText("✓ pass");
  });

  test("settings the diagnostic never used do not mark it stale, and new designs are listed as not run", async ({ page }) => {
    await page.locator("#authoring > summary").click();
    const seed = page.getByLabel("Seed");
    await seed.fill("7");
    await seed.press("Tab");
    await expect(page.locator("#header")).not.toContainText("STALE");
    await page.getByLabel("New design id").fill("deeper");
    await page.getByLabel("Change in millimetres", { exact: true }).fill("50");
    await seed.fill("8");
    await seed.press("Tab");
    await expect(page.getByLabel("New design id")).toHaveValue("deeper");
    await page.getByRole("button", { name: "Add" }).click();
    await expect(page.locator("#header")).toContainText("NOT RUN · deeper");
  });

  test("a draft that redefines a shown design hides its result", async ({ page }) => {
    await page.locator("#authoring > summary").click();
    await page.getByLabel("New design id").fill("screen");
    await page.getByLabel("Change in millimetres", { exact: true }).fill("500");
    await page.getByRole("button", { name: "Add" }).click();
    await expect(page.locator("#header")).toContainText("STALE");
    await design(page, "Shelf 150 mm lower, with screen");
    await expect(checkRow(page, "reach")).toContainText("stale");
    await expect(inspector(page)).not.toContainText("Spare reach");
    await expect(page.locator("#exports")).toContainText("Downloads hold the stored run, not your draft");
  });

  test("does not compare with a stale baseline", async ({ page }) => {
    await page.getByRole("combobox", { name: "Baseline" }).selectOption("lower");
    await page.locator("#authoring > summary").click();
    const delta = page.getByLabel("lower shelf.top_y change in millimetres");
    await delta.fill("500");
    await delta.press("Tab");
    await design(page, "Base");
    await expect(page.locator("#changes")).toContainText("Not compared: the baseline is stale");
    await expect(page.getByRole("checkbox", { name: /Overlay/ })).toBeDisabled();
  });

  test("forgets an earlier validation once the text changes", async ({ page }) => {
    await page.locator("#authoring > summary").click();
    await page.getByRole("button", { name: "Validate against contract" }).click();
    await expect(page.locator("#validation")).toContainText("Valid under");
    await page.getByText("Full experiment JSON").click();
    await page.getByLabel("Experiment JSON").fill('{"broken":1}');
    await expect(page.locator("#validation")).toHaveCount(0);
    await page.getByRole("button", { name: "Validate against contract" }).click();
    await expect(page.locator("#authoring")).toContainText("not applied");
    await expect(page.locator("#validation")).toHaveCount(0);
  });

  test("an answer that arrives after more typing is not shown beside it", async ({ page }) => {
    await page.route("**/validate", async (route) => {
      await new Promise((done) => setTimeout(done, 500));
      await route.continue();
    });
    await page.locator("#authoring > summary").click();
    await page.getByText("Full experiment JSON").click();
    const answered = page.waitForResponse("**/validate");
    await page.getByRole("button", { name: "Validate against contract" }).click();
    await page.getByLabel("Experiment JSON").fill('{"broken":1}');
    await answered;
    await expect(page.locator("#validation")).toHaveCount(0);
  });

  test("refuses a draft that repeats a design id", async ({ page }) => {
    await page.locator("#authoring > summary").click();
    await page.getByText("Full experiment JSON").click();
    const json = page.getByLabel("Experiment JSON");
    const draft = JSON.parse(await json.inputValue());
    draft.designs.push(draft.designs[1]);
    await json.fill(JSON.stringify(draft));
    await page.getByRole("button", { name: "Apply JSON" }).click();
    await expect(page.locator("#authoring")).toContainText("must not repeat");
  });

  test("unlocks the form when Back restores the page", async ({ page }) => {
    await page.route("**/run", () => {}); // never answered, so the form stays locked
    await page.route("**/capabilities", (route) => route.fulfill({ json: { run: true } }));
    await page.reload();
    await page.locator("#authoring > summary").click();
    await page.getByRole("button", { name: "Run draft on the service" }).click();
    await expect(page.getByLabel("Identities")).toBeDisabled();
    await page.evaluate(() => dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
    await expect(page.getByLabel("Identities")).toBeEnabled();
  });

  test("does not rank simultaneous static changes", async ({ page }) => {
    await design(page, "Shelf 150 mm lower, with screen");
    await expect(page.locator("#changes")).toContainText("no order in time");
    await expect(page.locator("#changes")).not.toContainText("first changed");
  });

  test("shows each paired analysis record when the design branch supplies one", async ({ page }) => {
    const bundle = await page.evaluate(() => JSON.parse(document.getElementById("bundle-data")!.textContent!));
    const recorded = bundle.comparisons.filter((c: any) => c.record);
    test.skip(!recorded.length, "studies.analysis is on the design branch");
    for (const c of recorded) {
      await expect(page.locator(`#record-${c.candidate}`)).toContainText(c.record.verdict);
      await expect(page.locator(`#record-${c.candidate}`)).toContainText(c.record.interval_note);
    }
    await expect(page.locator("#records")).toContainText("PAIRED ANALYSIS");
  });

  test("shows what blocks sight and that the engine verified the run", async ({ page }) => {
    await design(page, "Shelf 150 mm lower, with screen");
    await expect(page.locator("#view3d")).toContainText("hits screen");
    await expect(page.locator("#header")).not.toContainText("UNVERIFIED");
  });

  test("validates a draft against Codex's contract", async ({ page }) => {
    await page.locator("#authoring > summary").click();
    await page.getByRole("button", { name: "Validate against contract" }).click();
    await expect(page.locator("#validation")).toContainText("Valid under the experiment contract. It has not been run.");
    const identities = page.getByLabel("Identities");
    await identities.fill("0");
    await identities.press("Tab");
    await page.getByRole("button", { name: "Validate against contract" }).click();
    await expect(page.locator("#validation")).toContainText("population.identities");
  });

  test("rejects broken JSON without losing the draft", async ({ page }) => {
    await page.locator("#authoring > summary").click();
    await page.getByText("Full experiment JSON").click();
    await page.getByLabel("Experiment JSON").fill("{ not json");
    await page.getByRole("button", { name: "Apply JSON" }).click();
    await expect(page.locator("#authoring")).toContainText("Not applied");
    await expect(page.getByLabel("Identities")).toHaveValue("1000");
    await expect(page.getByLabel("Experiment JSON")).toHaveValue("{ not json");
    await page.getByRole("button", { name: "Validate against contract" }).click();
    await expect(page.locator("#authoring")).toContainText("changes that are not applied");
    await expect(page.locator("#validation")).toHaveCount(0);
  });

  test("refuses JSON of the wrong shape and keeps working", async ({ page }) => {
    await page.locator("#authoring > summary").click();
    await page.getByText("Full experiment JSON").click();
    await page.getByLabel("Experiment JSON").fill('{"designs":[],"actions":[]}');
    await page.getByRole("button", { name: "Apply JSON" }).click();
    await expect(page.locator("#authoring")).toContainText("Not applied: search.variables is missing");
    await expect(page.locator("#header")).not.toContainText("STALE");
    await design(page, "Shelf 150 mm lower");
    await expect(inspector(page)).toContainText("Spare reach 66.90 mm");
  });

  test("works from the keyboard", async ({ page }) => {
    await page.getByRole("radio", { name: "Base", exact: true }).focus();
    await page.keyboard.press("ArrowDown");
    await expect(page.getByRole("radio", { name: "Shelf 150 mm lower", exact: true })).toBeChecked();
    await expect(page.getByRole("radio", { name: "Shelf 150 mm lower", exact: true })).toBeFocused();
    await page.getByRole("button", { name: "Front" }).focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: "Front" })).toBeFocused();
    const canvas = page.locator("#view3d canvas");
    await canvas.focus();
    const before = await canvas.screenshot();
    await page.keyboard.press("-");
    expect((await canvas.screenshot()).equals(before)).toBe(false);
  });

  test("has no automatically detectable accessibility violations", async ({ page }) => {
    for (const summary of await page.locator("#more summary").filter({ hasNotText: "Export" }).all()) await summary.click();
    const result = await new AxeBuilder({ page }).analyze();
    expect(result.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  });

  test("downloads the checks and a report that opens offline", async ({ page, context }, info) => {
    const [csvFile] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Download checks (CSV)" }).click(),
    ]);
    const csv = readFileSync(await csvFile.path(), "utf8");
    expect(csv).toContain("base.reach,reach,fail,outside_outer_bound");

    const [htmlFile] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("link", { name: "Download offline report (HTML)" }).click(),
    ]);
    const path = info.outputPath("report.html");
    await htmlFile.saveAs(path);
    const offline = await context.newPage();
    const requests: string[] = [];
    offline.on("request", (r) => requests.push(r.url()));
    offline.on("pageerror", (e) => problems.push(String(e)));
    await context.setOffline(true);
    await offline.goto(pathToFileURL(path).href);
    await expect(offline.locator("body[data-ready]")).toBeAttached();
    await expect(offline.locator("#inspector")).toContainText("Shortfall 22.68 mm");
    expect(await drawn(offline)).toBeGreaterThan(1000);
    await offline.locator("#authoring > summary").click();
    await expect(offline.getByRole("button", { name: "Validate against contract" })).toBeDisabled();
    expect(requests.filter((u) => !u.startsWith("file:") && !u.startsWith("blob:"))).toEqual([]);
    await context.setOffline(false);
  });

  test("the command line produces the same report", async ({ page }, info) => {
    const path = info.outputPath("cli.html");
    execFileSync("uv", ["run", "python", "-m", "reports", "html", "-o", path], { cwd: ROOT });
    await open(page, pathToFileURL(path).href);
    await expect(inspector(page)).toContainText("Shortfall 22.68 mm");
  });
});

test("a simulated recommendation is shown with its label beside it", async ({ page }, info) => {
  const path = info.outputPath("simulated.html");
  execFileSync("uv", ["run", "python", "-m", "tests.browser.invented", path, "--simulated"], { cwd: ROOT });
  await open(page, pathToFileURL(path).href);
  const label = "simulated, not tested on real people";
  await expect(page.locator("#header")).toContainText(`SIMULATED · ${label}`);
  await expect(page.locator("#header")).not.toContainText("FIXTURE ·");
  const search = page.locator("#record-search [role=note]");
  await expect(search).toContainText(`${label.toUpperCase()} · The search of the simulated study shown.`);
  await expect(search).toContainText("Claimed by this run, not confirmed.");
  await expect(search).toContainText("simulated passes, not verified ones");
  await expect(search).not.toContainText("FROM A SEPARATE FILE");
  const shown = page.locator("#recommendation");
  await expect(shown).toBeVisible();
  await expect(shown).toContainText(`${label}: the simulation recommends lower.`);
  await expect(shown).toContainText("Not assessed: visibility");
});

test("a search record is the study's own only if the comparisons shown came from it", () => {
  const bundle = (fixture_label: string, record: object) => ({
    run: { fixture_label }, comparisons: [{ record }],
    search: { simulated: { label: "simulated" }, candidates: [{ comparison: { change: 1 } }] },
  }) as any;
  expect(ownSearch(bundle("simulated. Synthetic.", { change: 1 }))).toBe(true);
  expect(ownSearch(bundle("simulated. Synthetic.", { change: 2 }))).toBe(false); // --design replaced it
  expect(ownSearch(bundle("Constructed example", { change: 1 }))).toBe(false);
  expect(simulatedRun(bundle("Constructed example", { change: 1 }))).toBeUndefined();
});

test.describe("motion run from the engine", () => {
  test.beforeEach(({ page }) => open(page, MOTION));

  test("replays the stored chair attempts and jumps to the collision", async ({ page }) => {
    await expect(page.locator("#header")).toContainText("Synthetic motion: chair");
    await expect(page.locator("#header")).toContainText("translating spheres");
    await expect(inspector(page)).toContainText("? unknown");
    await expect(inspector(page)).toContainText("other routes were not ruled out");
    await expect(page.locator("#timeline")).toContainText("can be after first contact");
    await expect(page.getByRole("radio", { name: /^route-0/ })).toHaveCount(3);
    const canvas = page.locator("#view3d canvas");
    const start = await canvas.screenshot();
    await page.getByRole("button", { name: "Nearest collision" }).click();
    await expect(page.locator("#check-detail")).toContainText("collision");
    await expect(page.locator("#check-detail")).toContainText("curb");
    expect(await differing(page, start, await canvas.screenshot())).toBeGreaterThan(200);
    expect(await drawn(page, "#viewplan")).toBeGreaterThan(500);
    await expect(page.locator("#compare")).toContainText("This run has one design");
  });
});

test.describe("with the real service", () => {
  test("submits an edited draft and shows the unresolved ledger it stored", async ({ page }) => {
    test.setTimeout(120_000);
    await open(page, SERVICE);
    await page.locator("#authoring > summary").click();
    const identities = page.getByLabel("Identities");
    await identities.fill("60");
    await identities.press("Tab");
    await page.getByRole("button", { name: "Run draft on the service" }).click();
    await expect(page.locator("#header")).toContainText("Full task: kitchen-retrieve-fill-serve", { timeout: 60_000 });
    await expect(page.locator("#header")).toContainText("No solver ran");
    await expect(page.locator("#header")).toContainText("INCOMPLETE RUN");
    await expect(page.locator("#header")).not.toContainText("STALE");
    await expect(inspector(page)).toContainText("? unknown");
    await expect(page.locator("#selectors")).toContainText("Listing 50 of 60");
    await page.getByLabel("Candidate").selectOption("lower");
    await expect(page.getByRole("button", { name: "60 of 60 bodies, provisional outcome: unknown → unknown" })).toBeEnabled();
    await expect(page.locator("#compare")).toContainText("over 120 paired trials");
    await expect(page.locator("#header")).not.toContainText("UNVERIFIED");
    // The run opened at its own address; the first page still shows what it did before.
    await expect(page).toHaveURL(/\/runs\//);
    const other = await page.context().newPage();
    await open(other, SERVICE);
    await expect(other.locator("#header")).toContainText("Kitchen shelf");
    await other.close();

    // What was loaded at start stays on the new run's page, and says it may not match.
    await expect(page.locator("#records h3").last()).toContainText("status in record: unverified");
    await expect(page.locator("#records")).toContainText("may use a different experiment");

    // Run it again without pairing: the studio must not match bodies across designs.
    await page.locator("#authoring > summary").click();
    await page.getByText("Full experiment JSON").click();
    const json = page.getByLabel("Experiment JSON");
    await json.fill((await json.inputValue()).replace('"pair_across_designs": true', '"pair_across_designs": false'));
    await page.getByRole("button", { name: "Apply JSON" }).click();
    await page.getByRole("button", { name: "Run draft on the service" }).click();
    await expect(page.locator("#compare")).toContainText("NOT PAIRED", { timeout: 60_000 });
    await expect(page.locator("#summary-table")).toHaveCount(0);
    await design(page, "lower");
    await expect(page.locator("#changes")).toContainText("not run on the same draws");
    await expect(page.getByRole("checkbox", { name: /Overlay/ })).toBeDisabled();
  });
});

test.describe("invented test data", () => {
  test.beforeEach(({ page }) => open(page, INVENTED));

  test("is labelled invented, incomplete and provisional, and stays text", async ({ page }) => {
    const header = page.locator("#header");
    await expect(header).toContainText("INVENTED TEST DATA");
    await expect(header).toContainText("UNVERIFIED");
    await expect(header).toContainText("INCOMPLETE RUN · 7 of 16");
    await expect(header).toContainText("PROVISIONAL · 3 of 7");
    await expect(page.locator("#exports")).toContainText("</script><b>so is this</b>");
  });

  test("attributes a recommendation stored in an unconfirmed file", async ({ page }) => {
    await page.getByRole("combobox", { name: "Candidate" }).selectOption("lower");
    await expect(page.locator("#recommendation")).toHaveText("Claimed by this run, not confirmed: Lower is certified safe.");
  });

  test("shows every field of every design record, on the page and in the exported report", async ({ page }, info) => {
    const search = JSON.parse(readFileSync(join(ROOT, "tests/browser/design-record.json"), "utf8"));
    const bundle = await page.evaluate(() => JSON.parse(document.getElementById("bundle-data")!.textContent!));
    const patch = JSON.parse(readFileSync(join(ROOT, "tests/browser/patch-record.json"), "utf8"));
    const wanted: [string, unknown][] = [["#record-search", search], ["#linked-1", patch],
      ...bundle.comparisons.filter((c: any) => c.record).map((c: any) => [`#record-${c.candidate}`, c.record] as [string, unknown])];
    expect(wanted.length).toBeGreaterThan(1);
    // Every name and value of the record, in order. A dropped, reworded or rounded one fails.
    const walk = (value: unknown): string[] => {
      if (value === null || typeof value !== "object") return [value === "" ? '""' : String(value)];
      const entries = Object.entries(value);
      if (!entries.length) return [Array.isArray(value) ? "[]" : "{}"];
      return entries.flatMap(([name, item]) => [Array.isArray(value) ? `[${name}]` : name, ...walk(item)]);
    };
    // Present is not enough: each value must be drawn inside the panel with room to read it.
    const unreadable = (shown: typeof page) => shown.locator("#records-body").evaluate((panel) => {
      const edge = panel.getBoundingClientRect();
      return [...panel.querySelectorAll<HTMLElement>(".leaf")].filter((leaf) => {
        const box = leaf.getBoundingClientRect();
        const style = getComputedStyle(leaf);
        return !box.height || style.visibility !== "visible" || box.left < edge.left - 1 || box.right > edge.right + 1
          || leaf.parentElement!.getBoundingClientRect().width < 60;
      }).length;
    });
    const check = async (shown: typeof page) => {
      for (const [selector, record] of wanted) {
        await expect(shown.locator(selector)).toBeVisible();
        expect(await shown.locator(`${selector} dt, ${selector} .leaf`).allInnerTexts()).toEqual(walk(record));
      }
      await expect(shown.locator("#records")).toContainText("FROM A SEPARATE FILE");
      await expect(shown.locator("#records")).toContainText("Claimed by this run, not confirmed");
      await expect(shown.locator("#linked-1 h3")).toContainText("status in record: unverified");
      // An entry the bundle file says was computed is not passed off as computed here.
      await expect(shown.locator("#linked-0 h3")).toContainText("not available");
      await expect(shown.locator("#linked-0")).toContainText("FROM THE BUNDLE FILE");
      await expect(shown.locator("#linked-0")).toContainText("INVENTED, written for tests");
    };
    await check(page);
    const download = page.waitForEvent("download");
    await page.getByRole("link", { name: "Download offline report (HTML)" }).click();
    const report = info.outputPath("report.html");
    await (await download).saveAs(report);
    const offline = await page.context().newPage();
    await offline.goto(pathToFileURL(report).href);
    await check(offline);
    for (const width of [1440, 420]) {
      await offline.setViewportSize({ width, height: 900 });
      expect(await unreadable(offline), `at ${width} px`).toBe(0);
    }
    await offline.emulateMedia({ media: "print" });
    expect(await unreadable(offline), "in print").toBe(0);
  });

  test("marks records stale when any part of the draft changes", async ({ page }) => {
    await expect(page.locator("#records-stale")).toBeHidden();
    await page.locator("#authoring > summary").click();
    await page.getByText("Full experiment JSON").click();
    const json = page.getByLabel("Experiment JSON");
    const draft = JSON.parse(await json.inputValue());
    draft.population.identities += 1;
    await json.fill(JSON.stringify(draft));
    await page.getByRole("button", { name: "Apply JSON" }).click();
    await expect(page.locator("#records-stale")).toBeVisible();
  });

  test("keeps validated and provisional results apart and filters by cell", async ({ page }) => {
    await page.getByLabel("Table of").selectOption("reach");
    await expect(page.locator("#matrix-validated caption")).toContainText("2 of 4 saved bodies");
    await expect(page.locator("#matrix-provisional caption")).toContainText("2 of 4 saved bodies");
    await page.getByRole("button", { name: "1 of 4 bodies, claimed validated reach: fail → pass" }).click();
    await expect(page.locator("#selectors")).toContainText("Bodies (1 of 4)");
    await expect(page.getByRole("radio", { name: /Invented body 1/ })).toBeChecked();
    await expect(inspector(page)).toContainText("Lower · Invented body 1");
    await page.getByRole("button", { name: "Clear filter" }).click();
    await expect(page.locator("#selectors")).toContainText("Bodies (4 of 4)");
  });

  test("keeps unknown, error and missing in the denominator", async ({ page }) => {
    await page.getByLabel("Table of").selectOption("reach");
    const provisional = page.locator("#matrix-provisional");
    await expect(provisional.getByRole("button", { name: "1 of 4 bodies, provisional reach: unknown → pass" })).toBeEnabled();
    await expect(provisional.getByRole("button", { name: "1 of 4 bodies, provisional reach: fail → not assessed" })).toBeEnabled();
    await page.getByLabel("Table of").selectOption("outcome");
    await expect(provisional.getByRole("button", { name: "1 of 4 bodies, provisional outcome: error → pass" })).toBeEnabled();
    await page.getByLabel("Group").selectOption("stature=tall");
    await expect(page.locator("#summary-table caption")).toContainText("2 saved bodies in stature=tall");
  });

  test("scrubs to the stored collision and changes strategy", async ({ page }) => {
    await body(page, /Invented body 1/);
    const readout = page.locator("#time-readout");
    await expect(readout).toContainText("t = 0.00 s · frame 1 of 5");
    await page.getByRole("button", { name: "Nearest collision" }).click();
    await expect(readout).toContainText("t = 1.00 s");
    await expect(page.locator("#check-detail")).toContainText("door clearance");
    await expect(page.locator("#check-detail")).toContainText("Short of the required clearance by 12.00 mm");
    await page.getByRole("slider", { name: "Time in trajectory" }).press("End");
    await expect(readout).toContainText("frame 5 of 5");
    await page.locator("#tables > summary").click();
    await expect(page.locator("#tables")).toContainText("hand on handle");
    await page.getByRole("radio", { name: /^lean/ }).check();
    await expect(readout).toContainText("frame 1 of 5");
  });

  test("plays the trajectory and pauses", async ({ page }) => {
    await page.clock.install({ time: 0 });
    await open(page, INVENTED);
    await page.clock.pauseAt(60_000); // only runFor moves time from here
    const readout = page.locator("#time-readout");
    await page.getByRole("button", { name: "Play" }).click();
    await page.clock.runFor(250);
    await expect(readout).toContainText("frame 2 of 5");
    await page.getByRole("button", { name: "Pause" }).click();
    await page.clock.runFor(1000);
    await expect(readout).toContainText("frame 2 of 5");
    await page.getByRole("button", { name: "Play" }).click();
    await page.clock.runFor(2000);
    await expect(readout).toContainText("frame 5 of 5");
    await expect(page.getByRole("button", { name: "Play" })).toBeVisible();
  });

  test("changing the selection stops playback", async ({ page }) => {
    await page.getByRole("button", { name: "Play" }).click();
    await body(page, /Invented body 2/);
    await expect(page.getByRole("button", { name: "Play" })).toBeVisible();
    const readout = await page.locator("#time-readout").textContent();
    await page.waitForTimeout(500);
    await expect(page.locator("#time-readout")).toHaveText(readout!);
  });

  test("toggles change what is drawn", async ({ page }) => {
    await page.getByRole("slider", { name: "Time in trajectory" }).press("End");
    const canvas = page.locator("#view3d canvas");
    for (const name of ["Forces", "Stored surface", "Cut at body plane", "Sight and reach lines"]) {
      const before = await canvas.screenshot();
      await page.getByRole("checkbox", { name }).click();
      expect(await differing(page, before, await canvas.screenshot()), name).toBeGreaterThan(50);
    }
    const before = await canvas.screenshot();
    await page.getByRole("button", { name: "Eye view" }).click();
    expect(await differing(page, before, await canvas.screenshot())).toBeGreaterThan(1000);
  });

  test("an ambiguous fact can be answered and makes results stale", async ({ page }) => {
    await page.locator("#authoring > summary").click();
    await page.getByLabel("door.hinge_side (not in source)").selectOption("left");
    await expect(page.locator("#header")).toContainText("STALE");
    const [file] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Download overrides.json" }).click(),
    ]);
    expect(JSON.parse(readFileSync(await file.path(), "utf8")))
      .toEqual([{ node: "door", field: "hinge_side", value: "left" }]);
  });

  test("has no automatically detectable accessibility violations", async ({ page }) => {
    for (const summary of await page.locator("#more summary").filter({ hasNotText: "Export" }).all()) await summary.click();
    const result = await new AxeBuilder({ page }).analyze();
    expect(result.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  });

  test("fits a narrow screen without sideways scrolling", async ({ page }) => {
    await page.setViewportSize({ width: 420, height: 900 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(420);
  });
});

test("writes out characters that could reorder or hide record text", () => {
  expect(shownText("05\u202e.0")).toBe("05\\u{202e}.0");
  expect(shownText("0.5")).toBe('"0.5"');
  expect(shownText("null")).toBe('"null"');
  expect(shownText("plain words")).toBe("plain words");
});

test("never shows a nonzero measurement as zero", () => {
  expect(formatValue(-1e-7, "m")).toBe("-0.0001 mm");
  expect(formatValue(0.001, "deg")).toBe("0.001°");
  expect(formatValue(0, "m")).toBe("0.00 mm");
});

test("names a kitchen from its edits", () => {
  expect(plainName([])).toBe("Today’s kitchen");
  expect(plainName([["shelf.top_y", -0.1]])).toBe("Shelf 10 cm lower");
  expect(plainName([["shelf.top_y", 0.05]])).toBe("Shelf 5 cm higher");
  expect(plainName([["cup.rest_z", -0.025]])).toBe("Cup 2.5 cm further back");
  expect(plainName([["cup.rest_z", 0.1], ["shelf.top_y", -0.2]])).toBe("Shelf 20 cm lower, cup 10 cm further forward");
  expect(plainName([["shelf.top_y", -0.000001]])).toBe("Shelf 0.0001 cm lower");
  expect(withWhat([["cup.rest_z", 0.1], ["shelf.top_y", -0.2]])).toBe("the shelf 20 cm lower and the cup 10 cm further forward");
});

test("never turns an error or a gap into an answer", () => {
  const trial = (status: string | null, checks: [string, string][] = []) =>
    ({ status, checks: checks.map(([predicate, s]) => ({ predicate, status: s })) }) as any;
  expect([undefined, trial(null), trial("error"), trial("unknown"), trial("fail"), trial("pass")].map(stateOf))
    .toEqual(["none", "none", "none", "unsure", "reach", "managed"]);
  expect(stuckAt(trial("unknown", [["step:approach", "pass"], ["step:open", "unknown"], ["step:take", "unknown"]]))).toBe("open");
  expect(stuckAt(trial("unknown", [["step:approach", "pass"], ["step:open", "pass"], ["step:take", "pass"]]))).toBe("rest");
  expect(stuckAt(trial("unknown"))).toBe("unrecorded");
});

test.describe("what the plain page may say", () => {
  /** The invented take-a-cup study, with the wording the reports layer gives its verdict. */
  const made = new Map<boolean, string>();
  function study(recommended = false): any {
    if (!made.has(recommended)) {
      made.set(recommended, execFileSync("uv", ["run", "python", "-c",
        "from tests.browser.invented import retrieve_bundle;" +
        `print(retrieve_bundle(recommended=${recommended ? "True" : "False"}).model_dump_json(by_alias=True))`,
      ], { cwd: ROOT }).toString());
    }
    return JSON.parse(made.get(recommended)!);
  }
  /** The study with every result of a design set by `outcomes`: "pass", "unknown" or nothing. */
  function tallied(outcomes: Record<string, (string | null)[]>) {
    const b = study();
    b.trials = Object.entries(outcomes).flatMap(([design, row]) => row.flatMap((status, i) =>
      status ? [{ design, body: `b${i + 1}`, policy: "standing", status, checks: [] }] : []));
    return b;
  }

  test("turns to the recommended kitchen, and says apart that another had a higher count", () => {
    const b = study(true);
    expect(qualifies(b)).toBe(true);
    expect(bestDesign(b).id).toBe("lower");
    const change = changeFromToday(b);
    expect(change.title).toBe("1 managed it today. 1 did with this change.");
    expect(change.lines).toEqual([
      "The change the simulation suggests: the shelf 10 cm lower.",
      "Another kitchen had a higher count: 3, with the cup 10 cm further forward. It is not the one suggested.",
      "2 are not sure and 1 has no result with this change.",
    ]);
    expect(stillUnsure(b)).toBe("But 2 are not sure and 1 has no result.");
    expect(hint(b).slice(0, 3)).toEqual([
      "The simulation suggests the shelf 10 cm lower: 1 person managed it there. Today’s kitchen has 1.",
      "Another kitchen had a higher count: 3, with the cup 10 cm further forward. It is not the one suggested.",
      "But 2 are not sure and 1 has no result with the suggested change.",
    ]);
  });

  test("says who has no result instead of that everyone got an answer", () => {
    const b = tallied({ base: ["pass", "pass", "pass", "pass"], lower: ["pass", null, "pass", "pass"],
      forward: ["pass", "pass", "pass", "pass"] });
    expect(stillUnsure(b)).toBe("But in one changed kitchen, 1 has no result.");
    const better = tallied({ base: ["pass", "unknown", "unknown", "unknown"], lower: ["pass", "pass", "pass", null],
      forward: ["pass", "unknown", "unknown", "unknown"] });
    expect(stillUnsure(better)).toBe("But 1 has no result.");
  });

  test("takes its caveats from the changed kitchens where today’s is as high as any", () => {
    const tied = tallied({ base: ["pass", "pass", "pass", "pass"], lower: ["pass", "pass", "pass", "pass"],
      forward: ["pass", "unknown", "unknown", "unknown"] });
    expect(stillUnsure(tied)).toBe("But in one changed kitchen, 3 are not sure.");
    expect(why(tied)).toContain("With so many people not sure");
    expect(changeFromToday(tied).lines).toEqual(["4 people managed it today. One changed kitchen had the same count.",
      "But in one changed kitchen, 3 are not sure."]);
    expect(hint(tied).slice(0, 2)).toEqual([
      "With the shelf 10 cm lower the count was the same as today’s: 4 people managed it in each.",
      "But in one changed kitchen, 3 are not sure, so a change could still turn out better.",
    ]);
  });

  test("says why a gain made only of people not sure before proves nothing", () => {
    const why7 = "were “not sure” in today’s kitchen, not proven unable. So we can’t say the change is what helped them.";
    const two = tallied({ base: ["pass", "unknown", "unknown", "unknown"], lower: ["pass", "pass", "pass", "unknown"],
      forward: ["pass", "unknown", "unknown", "unknown"] });
    expect(why(two)).toBe(`The 2 extra people ${why7}`);
    expect(hint(two)[1]).toBe(`The 2 extra people ${why7}`);
    expect(stillUnsure(two)).toBe("But 1 is not sure.");
    const one = tallied({ base: ["pass", "unknown", "unknown", "unknown"], lower: ["pass", "pass", "unknown", "unknown"],
      forward: ["pass", "unknown", "unknown", "unknown"] });
    expect(why(one)).toBe(`The 1 extra person ${why7.replace("were", "was")}`);
    // two kitchens tie: the one shown is named, and neither change is credited
    const tied = tallied({ base: ["pass", "unknown", "unknown", "unknown"], lower: ["pass", "pass", "unknown", "unknown"],
      forward: ["pass", "unknown", "pass", "unknown"] });
    expect(stillUnsure(tied)).toBe("But with the shelf 10 cm lower, 2 are not sure.");
    // the kitchens add different people, so no number is true of both
    const tiedWhy = "were “not sure” in today’s kitchen, not proven unable. So we can’t say a change is what helped them.";
    expect(hint(tied)[1]).toBe(`The extra people in each ${tiedWhy}`);
    const alike = tallied({ base: ["pass", "unknown", "unknown", "unknown"], lower: ["pass", "pass", "unknown", "unknown"],
      forward: ["pass", "pass", "unknown", "unknown"] });
    expect(hint(alike)[1]).toBe(`The 1 extra person ${tiedWhy.replace("were", "was")}`);
    // where someone who managed it today is lost, the added people are not "extra"
    const swapped = tallied({ base: ["pass", "pass", "unknown", "unknown"], lower: ["unknown", "pass", "pass", "pass"],
      forward: ["pass", "unknown", "pass", "pass"] });
    expect(hint(swapped)[1]).toBe(`The 2 people who managed it only with a change ${tiedWhy}`);
    const uneven = tallied({ base: ["pass", "pass", "unknown", "unknown"], lower: ["unknown", "pass", "pass", "pass"],
      forward: ["pass", "pass", "pass", "unknown"] });
    expect(hint(uneven)[1]).toBe(`The people in each who managed it only with a change ${tiedWhy}`);
    // someone shown unable today, or nobody gained: the gain is not all doubt
    const proven = tallied({ base: ["pass", "fail", "unknown", "unknown"], lower: ["pass", "pass", "pass", "unknown"],
      forward: ["pass", "unknown", "unknown", "unknown"] });
    expect(why(proven)).toBe("No change could be shown to be surely better than today’s kitchen.");
    expect(hint(proven).join(" ")).not.toContain("proven unable");
    const none = tallied({ base: ["pass", "pass", "unknown", "unknown"], lower: ["pass", "pass", "unknown", "unknown"],
      forward: ["pass", "unknown", "unknown", "unknown"] });
    expect(why(none)).toContain("surely better");
    expect(why(study(true))).toContain("a suggestion from a computer model");
  });

  test("says when the body shape alone kept a person from a yes", () => {
    const b = tallied({ base: ["unknown", "pass", "pass", "pass"] });
    const steps = (take: string) => ["approach", "open", "take"].map((step) =>
      ({ predicate: `step:${step}`, status: step === "take" ? take : "pass" }));
    Object.assign(b.trials[0], { checks: steps("pass"), unresolved: ["arm_against_torso_not_modelled"] });
    const shape = "simple body shape can’t tell this person’s arm from their torso, so it could never say yes.";
    expect(caption(b, "base", "b1")).toBe(`Person 1, 1.50 m tall: not sure. The computer’s ${shape} That does not mean they can’t.`);
    b.trials[0].checks = steps("unknown");
    expect(caption(b, "base", "b1")).toBe(
      `Person 1, 1.50 m tall: not sure. The computer couldn’t find a way to take out the cup. Its ${shape} That does not mean they can’t.`);
    b.trials[0].unresolved = [];
    expect(caption(b, "base", "b1")).not.toContain("torso");
  });

  test("stands who can’t reach and who newly manages it where they can be seen", () => {
    const b = study();
    b.bodies = Array.from({ length: 40 }, (_, i) => ({ id: `b${i + 1}`, measurements_m: { stature: 1.7 } }));
    // as in a full study: one can't reach, fourteen are not sure today, seven of those manage it with a change
    const [reach, gained, open] = [34, [8, 11, 15, 18, 28, 29, 32], [2, 5, 13, 19, 23, 30, 31]];
    const row = (changed: boolean) => b.bodies.map((_: unknown, i: number) => i === reach ? "fail"
      : open.includes(i) || (!changed && gained.includes(i)) ? "unknown" : "pass");
    b.trials = [["base", row(false)], ["lower", row(true)], ["forward", row(false)]].flatMap(([design, statuses]) =>
      (statuses as string[]).map((status, i) => ({ design, body: `b${i + 1}`, policy: "standing", status, checks: [] })));
    for (const across of [10, 6]) {
      const seats = crowdSeats(b, 0, across);
      expect([...seats].sort((x, y) => x - y)).toEqual(b.bodies.map((_: unknown, i: number) => i));
      const at = (body: number) => seats.indexOf(body);
      expect(Math.abs(at(reach) - (across - 1) / 2)).toBeLessThan(1);
      expect(at(0)).toBeLessThan(across);
      for (const body of gained) expect(at(body)).toBeLessThan(across === 10 ? across : 2 * across);
      // those not sure are spread over every row behind the front, not run out partway back
      const behind = [...Array(Math.ceil(40 / across)).keys()].slice(1);
      const rows = open.map((body) => Math.floor(at(body) / across));
      for (const row of behind) expect(rows).toContain(row);
    }
    // whoever walks out stands in front, even as the only one of many who can't reach
    expect(crowdSeats(b, reach, 6).indexOf(reach)).toBeLessThan(6);
    expect(crowdSeats(study(), 2, 10).slice().sort()).toEqual([0, 1, 2, 3]);
  });

  test("does not take a verdict from another record for the study’s own", () => {
    const foreign = study();
    foreign.search.simulated.recommended = "cup.rest_z=+0.1"; // the comparisons still say none
    expect(qualifies(foreign)).toBe(false);
    const other = study(true);
    other.search.simulated.recommended = "cup.rest_z=+0.1";
    expect(qualifies(other)).toBe(false);
    other.search.simulated.recommended = null;
    expect(qualifies(other)).toBe(false);
    const unrun = study();
    unrun.run.experiment_ran = false;
    expect(qualifies(unrun)).toBe(false);
  });

  test("warns of missing results and never counts a kitchen without any as none managing it", () => {
    const b = study();
    expect(incomplete(b)).toContain("Some results are missing");
    const whole = tallied({ base: ["pass", "pass", "pass", "pass"], lower: ["pass", "pass", "pass", "pass"],
      forward: ["pass", "pass", "pass", "pass"] });
    expect(incomplete(whole)).toBe("");
    whole.run.complete = false;
    expect(incomplete(whole)).toContain("Some results are missing");
    const empty = tallied({ base: ["pass", "unknown", "pass", "pass"], lower: [] });
    expect(managedCount(empty, "lower")).toBe("No results stored");
    expect(managedCount(empty, "base")).toBe("3 of 4 managed it");
    const none = tallied({ forward: ["pass", "pass", "pass", "pass"] });
    expect(changeFromToday(none).title).toBe("No results are stored for today’s kitchen.");
    expect(hint(none)).toEqual(["No results are stored for today’s kitchen, so nothing can be compared with it."]);
  });

  test("compares nothing with a kitchen that has no results", () => {
    const suggested = study(true);
    suggested.trials = suggested.trials.filter((t: any) => t.design !== "lower");
    const change = changeFromToday(suggested);
    expect(change.title).toBe("1 person managed it today.");
    expect(change.lines).toEqual(["The change the simulation suggests: the shelf 10 cm lower.",
      "No results are stored for that kitchen, so it cannot be compared with today’s."]);
    expect(change.lost).toEqual([]);
    expect(hint(suggested)[0]).toBe("The simulation suggests the shelf 10 cm lower, but no results are stored for that kitchen, so it cannot be compared with today’s.");
    expect(hint(suggested).join(" ")).not.toMatch(/0 people|higher count|have no result/);

    const alone = tallied({ base: ["pass", "unknown", "pass", "pass"] });
    expect(changeFromToday(alone).lines).toEqual(["No results are stored for any changed kitchen, so no change can be compared with today’s."]);
    expect(hint(alone)[0]).toBe("No results are stored for any changed kitchen, so no change can be compared with today’s.");
    expect(stillUnsure(alone)).toBe("No results are stored for any changed kitchen.");
    expect(changeFromToday(tallied({ base: ["unknown", "unknown", "unknown", "unknown"], lower: ["unknown", "unknown", "unknown", "unknown"] })).title)
      .toBe("Nobody managed it in any kitchen, in the results stored.");

    // someone without a result there is not counted as not managing it
    const gap = study(true);
    gap.trials = gap.trials.filter((t: any) => !(t.design === "lower" && t.body === "b3"));
    expect(changeFromToday(gap).lost).toEqual([]);
    expect(changeFromToday(gap).lines.join(" ")).not.toContain("did not manage it there");

    const unknownToday = tallied({ forward: ["pass", "unknown", "pass", "pass"] });
    expect(stillUnsure(unknownToday)).toBe("But with the cup 10 cm further forward, 1 is not sure.");
  });

  test("tells only changes to the shelf and the cup", () => {
    expect(qualifies(study())).toBe(true);
    for (const edit of [["counter.depth", -0.03], ["shelf.top_y", "low"], ["toString", 1]]) {
      const b = study();
      b.designs[1].edits_m = [edit];
      expect(qualifies(b), String(edit)).toBe(false);
    }
  });

  test("says the cup is out of reach only where the outer reach check failed", () => {
    const b = study();
    expect(stateShort(b, "reach", "base")).toBe("can’t reach");
    expect(stateKey(b, "reach")).toContain("too far for their arm");
    b.trials.find((t: any) => t.status === "fail").checks = [{ predicate: "collision", status: "fail" }];
    expect(stateShort(b, "reach", "base")).toBe("can’t do it");
    expect(stateShort(b, "reach", "base", "b1")).toBe("can’t do it");
    expect(stateKey(b, "reach")).toBe("Can’t do it");
  });

  test("plays the taking of the cup slower, with the cup moving in step with the hand", () => {
    // Ten saved moments; the hand holds the cup still until the last one, then carries it out.
    const frames = Array.from({ length: 10 }, (_, i) => {
      const out = i === 9 ? 1 : 0;
      return { t: i, joints: { r_hand: [0.1 * out, 1.5 + 0.03 * out, 0.2 + 0.24 * out] },
        transforms: { cup: [1, 0, 0, 0.1 * out, 0, 1, 0, 0.03 * out, 0, 0, 1, 0.24 * out, 0, 0, 0, 1] } };
    }) as any;
    expect(paced(frames, "cup", 0)).toBe(0);
    expect(paced(frames, "cup", 0.65)).toBeCloseTo(8 / 9, 6); // the last saved step gets 35% of the playback
    expect(paced(frames, "cup", 1)).toBe(1);
    expect(paced(frames, "other", 0.4)).toBe(0.4);
    for (const u of [0.7, 0.8, 0.9, 1]) {
      const pose = poseAt(frames, paced(frames, "cup", u), true);
      const [x, y, z] = pose.joints.r_hand!;
      const [cx, cy, cz] = pose.transforms.cup.elements.slice(12, 15);
      expect(Math.hypot(x - cx, y - 1.5 - cy, z - 0.2 - cz)).toBeLessThan(1e-9);
    }
  });

  test("sets things on the counter and table only where the kitchen has them there", () => {
    const decor = { children: ["counter", "cupboard", "table", ""].map((name) => ({ name, visible: true })) };
    placeDecorations(decor as any, { scene: [
      { id: "counter", role: "counter", kind: "box", min: [-0.6, 0.86, 0], max: [0.6, 0.9, 0.6] },
      { id: "table", role: "table", kind: "box", min: [0.5, 0, 0.75], max: [1.3, 0.75, 1.25] },
    ] } as any);
    expect(decor.children.map((c) => c.visible)).toEqual([true, false, false, true]);
  });
});

test.describe("plain front page of a simulated study", () => {
  type Info = { outputPath: (name: string) => string };
  /** An offline report of the invented take-a-cup study, opened from disk. */
  async function retrieve(page: Page, info: Info, verdict = "--retrieve") {
    const path = info.outputPath("retrieve.html");
    execFileSync("uv", ["run", "python", "-m", "tests.browser.invented", path, verdict], { cwd: ROOT });
    const url = pathToFileURL(path).href;
    await open(page, url);
    return url;
  }
  const plain = (page: Page) => page.locator("#plain");
  const stage = (page: Page) => page.locator("#story .s-stage");
  const story = (page: Page) => page.locator("#story canvas");
  /** The 3D picture alone: the words and controls that lie over it are left out. */
  const picture = (page: Page) => story(page).screenshot({ style: "#story .s-card { visibility: hidden !important; }" });
  const card = (page: Page, n: number) => page.locator(`#story .s-c${n}`);
  const person = (page: Page, n: number) => page.getByRole("button", { name: new RegExp(`^Person ${n},`) });
  const kitchen = (page: Page, name: string) => page.getByRole("radio", { name: new RegExp(`^${name} \\d`) }).check();
  const chosen = (page: Page) => page.locator("#results .p-chosen");
  const scrollWidth = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth);

  /** Scrolls to the end of the time chapter `n` holds the screen, and waits for the camera. */
  async function chapter(page: Page, n: number) {
    await page.evaluate((i) => {
      const holds = [0.12, 1.05, 0.55, 1.0, 0.55, 0.3, 0];
      const top = document.querySelector(`.s-c${i}`)!.getBoundingClientRect().top + scrollY;
      const bar = document.querySelector(".p-label")!.getBoundingClientRect().height;
      scrollTo({ top: Math.ceil(top - bar + holds[i] * innerHeight * 0.97), behavior: "instant" });
    }, n);
    await expect(stage(page)).toHaveAttribute("data-at", n === 6 ? "6.00" : new RegExp(`^${n}\\.(4|50)`));
  }

  test("opens on a story that says it is a simulation with no answer yet", async ({ page }, info) => {
    await retrieve(page, info);
    await expect(page.getByText("Computer simulation. Not tested on real people.", { exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Can 4 people reach this cup?");
    await expect(card(page, 0)).toContainText("The short answer: we can’t say yet.");
    await expect(card(page, 0)).toContainText("The results in this file have not been double-checked.");
    await expect(page.locator("#results .p-verdict")).toHaveText("We can’t say yet which kitchen works best");
    await expect(plain(page)).toContainText("4 virtual adults were each meant to try");
    await expect(plain(page)).toContainText("In 4 of 12 tries, the computer could not work out");
    await expect(plain(page)).toContainText("2 of 12 tries have no result.");
    await expect(page.locator("#technical")).toBeHidden();
    await expect(page.locator(".skip")).toHaveAttribute("href", "#results");
    await expect(stage(page)).toHaveAttribute("data-at", "0.00");
    const text = await plain(page).evaluate((element) => element.textContent!);
    expect(text).not.toMatch(/\b(trials?|witness|provisional|base|unknown|pass)\b|\u2014/i);
    await card(page, 0).getByRole("link", { name: "Skip to the results" }).click();
    await expect(page.locator("#results .p-verdict")).toBeInViewport();
  });

  test("tells each chapter with the stored counts as the page scrolls", async ({ page }, info) => {
    await retrieve(page, info);
    await chapter(page, 1);
    await expect(card(page, 1).locator("h2")).toHaveText("Person 3 gives it a try.");
    await expect(card(page, 1).locator(".s-end")).toBeVisible();
    await expect(card(page, 1).locator(".s-end")).toHaveText("1.70 m tall. The computer found a way to do it in today’s kitchen.");
    await expect(card(page, 1)).toContainText("The movement between 3 saved moments is filled in. Not shown at its real speed.");
    await chapter(page, 2);
    await expect(card(page, 2).locator(".s-counts li")).toHaveText(["1managed it", "1not sure", "1can’t reach", "1no result"]);
    await expect(card(page, 2)).toContainText("Not sure means the computer couldn’t work it out. It does not mean they can’t.");
    const first = await picture(page);
    await chapter(page, 3);
    await expect(card(page, 3).locator("li")).toHaveText(["Today’s kitchen", "Shelf 10 cm lower", "Cup 10 cm further forward"]);
    await expect(card(page, 3).locator("[aria-current]")).toHaveCount(1);
    await chapter(page, 4);
    await expect(card(page, 4).locator("h2")).toHaveText("1 managed it today. 3 did with this change.");
    await expect(card(page, 4)).toContainText("1 is not sure with this change.");
    await expect(card(page, 4)).toContainText("The highest count was with the cup 10 cm further forward.");
    await chapter(page, 5);
    await expect(card(page, 5)).toContainText("But 1 is not sure.");
    await expect(card(page, 5).locator("h2")).toHaveText("We can’t say yet which kitchen works best.");
    // The picture is a function of the scroll position alone: coming back draws it again.
    await chapter(page, 2);
    expect(await differing(page, first, await picture(page))).toBeLessThan(2000);
  });

  test("names a recommended kitchen as a suggestion", async ({ page }, info) => {
    await retrieve(page, info, "--recommended");
    await expect(card(page, 0)).toContainText("The short answer: the simulation suggests one change.");
    await expect(card(page, 5).locator("h2")).toHaveText("The simulation suggests: Shelf 10 cm lower.");
    await expect(page.locator("#results .p-verdict")).toHaveText("The simulation suggests: Shelf 10 cm lower");
    await expect(page.getByRole("radio", { name: /^Shelf 10 cm lower \d/ })).toBeChecked();
    await chapter(page, 4);
    await expect(card(page, 4).locator("h2")).toHaveText("1 managed it today. 1 did with this change.");
    await expect(card(page, 4)).toContainText("Another kitchen had a higher count: 3, with the cup 10 cm further forward.");
    await chapter(page, 5);
    await expect(card(page, 5)).toContainText("But 2 are not sure and 1 has no result.");
    await chapter(page, 6);
    await expect(page.locator(".s-kitchens button[aria-pressed=true]")).toContainText("Shelf 10 cm lower");
  });

  test("warns where results are missing, on the title screen and with the results", async ({ page }, info) => {
    await retrieve(page, info);
    const warning = "Some results are missing from this file";
    await expect(card(page, 0).getByText(warning)).toBeVisible();
    await expect(page.locator("#results .p-warning", { hasText: warning })).toBeVisible();
  });

  test("falls back to the words when the graphics context is lost, and comes back", async ({ page }, info) => {
    await retrieve(page, info);
    await chapter(page, 6);
    const before = await picture(page);
    await page.evaluate(() => {
      const canvas = document.querySelector<HTMLCanvasElement>("#story canvas")!;
      const lose = canvas.getContext("webgl2")!.getExtension("WEBGL_lose_context")!;
      (window as any).lose = lose;
      lose.loseContext();
    });
    await expect(page.locator("#story.no3d")).toBeVisible();
    await expect(story(page)).toBeHidden();
    await expect(card(page, 5).locator(".s-card")).toBeVisible();
    await expect(page.getByRole("button", { name: "See this in the room" })).toBeHidden();
    await page.evaluate(() => (window as any).lose.restoreContext());
    await expect(page.locator("#story.no3d")).toHaveCount(0);
    await chapter(page, 6);
    await expect.poll(async () => differing(page, before, await picture(page))).toBeLessThan(2000);
  });

  test("takes the keyboard into the picture only in the room, and announces a choice once", async ({ page }, info) => {
    await retrieve(page, info);
    await expect(story(page)).not.toHaveAttribute("tabindex", /.*/);
    const status = plain(page).locator("[role=status]");
    await expect(status).toHaveCount(1);
    await expect(status).toHaveText("");
    await chapter(page, 6);
    await expect(story(page)).toHaveAttribute("tabindex", "0");
    await page.getByRole("combobox", { name: "Person" }).selectOption("b2");
    await expect(status).toContainText("Person 2,");
    await chapter(page, 2);
    await expect(story(page)).not.toHaveAttribute("tabindex", /.*/);
  });

  test("counts every person, with those without a result", async ({ page }, info) => {
    await retrieve(page, info);
    const rows = page.locator("#results .p-row");
    await expect(rows).toHaveCount(3);
    await expect(rows.nth(0)).toContainText("Today’s kitchen");
    await expect(rows.nth(0)).toContainText("1 of 4 managed it");
    await expect(rows.nth(0)).toContainText("1 managed it, 1 not sure, 1 can’t reach, 1 no result");
    await expect(rows.nth(1)).toContainText("Shelf 10 cm lower");
    await expect(rows.nth(1)).toContainText("1 managed it, 2 not sure, 1 no result");
    await expect(rows.nth(2)).toContainText("Cup 10 cm further forward");
    await expect(rows.nth(2)).toContainText("3 of 4 managed it");
    await expect(page.locator("#results .p-key li")).toHaveCount(4);
    await expect(page.locator("#results .p-person")).toHaveCount(4);
    await expect(person(page, 4)).toHaveAccessibleName("Person 4, 1.80 m, no result");
    await expect(plain(page)).toContainText("The shortest person who managed it in any kitchen is 1.60 m tall.");
    await expect(plain(page)).toContainText("The highest count is 3, with the cup 10 cm further forward. Today’s kitchen has 1.");
    await expect(plain(page)).toContainText("Whether the change fits a budget");
    await expect(plain(page)).toContainText("constraint:something_new");
    // where everyone not sure stopped at one place, a sentence stands for the chart
    await expect(plain(page)).toContainText("In today’s kitchen, 1 of 4 is not sure. For that one, the computer couldn’t find a way to open the door.");
    await expect(page.locator("#results .p-stuck")).toHaveCount(0);
    await expect(plain(page)).toContainText("how heavy the cup is (0.3 kg)");
    await expect(plain(page)).not.toContainText("published figures");
  });

  test("says how far the computer got, and keeps the person across kitchens", async ({ page }, info) => {
    await retrieve(page, info);
    // The person who managed it in the most kitchens is shown first.
    await expect(person(page, 3)).toHaveAttribute("aria-pressed", "true");
    await expect(chosen(page)).toHaveText("Person 3, 1.70 m tall, managed it in this kitchen.");
    await person(page, 2).click();
    await expect(chosen(page)).toContainText("not sure. The computer couldn’t find a way to open the door.");
    await kitchen(page, "Shelf 10 cm lower");
    await expect(person(page, 2)).toHaveAttribute("aria-pressed", "true");
    await expect(chosen(page)).toContainText("couldn’t find a way to take out the cup");
    await person(page, 1).click();
    await expect(chosen(page)).toContainText("couldn’t find a way to walk up to the cabinet");
    await kitchen(page, "Today’s kitchen");
    await expect(chosen(page)).toContainText("can’t reach. Even at full stretch, the cup is too far away");
    await person(page, 4).click();
    await expect(chosen(page)).toContainText("no result. The computer hit an error.");
    await kitchen(page, "Shelf 10 cm lower");
    await expect(chosen(page)).toContainText("Nothing is stored for this person in this kitchen.");
    // The room at the end of the story shows the same choice.
    await page.getByRole("button", { name: "See this in the room" }).click();
    await expect(stage(page)).toHaveAttribute("data-at", "6.00");
    await expect(page.getByRole("combobox", { name: "Person" })).toHaveValue("b4");
    await expect(page.getByRole("button", { name: /^Shelf 10 cm lower/ })).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator(".s-said")).toContainText("There is no movement to show, so they stay in the crowd.");
    await expect(page.getByRole("button", { name: "Play" })).toBeHidden();
  });

  test("moves the person when played or dragged, and never by itself", async ({ page }, info) => {
    await retrieve(page, info);
    await chapter(page, 6);
    const scrub = page.getByRole("slider", { name: "Move through the movement" });
    await expect(scrub).toHaveValue("1000");
    const end = await picture(page);
    await page.waitForTimeout(300);
    expect(await differing(page, end, await picture(page))).toBeLessThan(100);
    await scrub.fill("0");
    await expect.poll(async () => differing(page, end, await picture(page))).toBeGreaterThan(1000);
    await page.getByRole("button", { name: "Play" }).click();
    await expect.poll(async () => Number(await scrub.inputValue())).toBeGreaterThan(0);
    await page.getByRole("button", { name: "Pause" }).click();
    const paused = await scrub.inputValue();
    await page.waitForTimeout(300);
    await expect(scrub).toHaveValue(paused);
    // The room turns from the keyboard.
    await story(page).focus();
    const before = await picture(page);
    for (let i = 0; i < 3; i++) await page.keyboard.press("ArrowLeft");
    await expect.poll(async () => differing(page, before, await picture(page))).toBeGreaterThan(1000);
  });

  test("opens the room beside the chosen person, with slim controls and the note folded away", async ({ page }, info) => {
    await retrieve(page, info);
    await chapter(page, 6);
    const note = page.locator(".s-card.dock .s-illustration");
    await expect(note).toBeHidden();
    const share = () => page.evaluate(() => (document.querySelector(".s-card.dock") as HTMLElement).offsetHeight / innerHeight);
    await page.setViewportSize({ width: 1440, height: 900 });
    await chapter(page, 6);
    expect(await share()).toBeLessThanOrEqual(0.18);
    const close = await picture(page);
    await page.getByRole("button", { name: "See everyone" }).click();
    await expect(page.getByRole("button", { name: "Look closer" })).toBeVisible();
    await expect.poll(async () => differing(page, close, await picture(page))).toBeGreaterThan(1000);
    await page.getByText("What’s real here?").click();
    await expect(note).toBeVisible();
    await page.getByText("What’s real here?").click();
    await page.setViewportSize({ width: 390, height: 844 });
    await chapter(page, 6);
    expect(await share()).toBeLessThanOrEqual(0.3);
    await expect(page.getByText("Swipe the kitchens sideways for more.")).toBeVisible();
  });

  test("chooses a person who is clicked in the room", async ({ page }, info) => {
    await retrieve(page, info);
    await chapter(page, 6);
    await page.getByRole("button", { name: "See everyone" }).click();
    const select = page.getByRole("combobox", { name: "Person" });
    const box = (await story(page).boundingBox())!;
    const found = new Set([await select.inputValue()]);
    for (let y = 0.3; y < 0.75 && found.size < 2; y += 0.04) {
      for (let x = 0.2; x < 0.8 && found.size < 2; x += 0.03) {
        await page.mouse.click(box.x + box.width * x, box.y + box.height * y);
        found.add(await select.inputValue());
      }
    }
    expect(found.size).toBe(2);
    await expect(page.locator(".s-said")).toContainText(`Person ${[...found][1].slice(1)},`);
    await expect(person(page, Number([...found][1].slice(1)))).toHaveAttribute("aria-pressed", "true");
  });

  test("cuts between still views and stored moments when motion is reduced", async ({ page }, info) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await retrieve(page, info);
    await expect(card(page, 1)).toContainText("The computer saved 3 moments of this movement.");
    await expect(plain(page)).not.toContainText("filled in");
    await page.evaluate(() => scrollTo({ top: document.querySelector(".s-c2")!.getBoundingClientRect().top + scrollY, behavior: "instant" }));
    await expect(stage(page)).toHaveAttribute("data-at", "2.50");
    await chapter(page, 6);
    const scrub = page.getByRole("slider", { name: "Move through the movement" });
    await scrub.fill("0");
    await page.waitForTimeout(500);
    const first = await picture(page);
    await scrub.fill("400"); // still before the second stored moment
    await page.waitForTimeout(500);
    expect(await differing(page, first, await picture(page))).toBeLessThan(100);
    await scrub.fill("600");
    await expect.poll(async () => differing(page, first, await picture(page))).toBeGreaterThan(1000);
  });

  test("draws clothed stand-ins where there is no body surface, and says so", async ({ page }, info) => {
    await retrieve(page, info);
    await expect(stage(page)).toHaveAttribute("data-figures", "stand-ins");
    await expect(card(page, 6)).toContainText("The figures are simple stand-ins");
    expect(await page.locator("#people-data").textContent()).toBe("null");
  });

  test("draws the real bodies where their surfaces can be rebuilt", async ({ page }, info) => {
    test.skip(!process.env.HS_GNM_WEIGHTS, "needs the GNM weights");
    await retrieve(page, info, "--gnm");
    await expect(stage(page)).toHaveAttribute("data-figures", "bodies");
    await expect(card(page, 6)).toContainText("Body shapes, room sizes and arm movements come from the simulation. The computer checked a simpler version of each body than the one drawn.");
    await chapter(page, 1);
    await expect(card(page, 1).locator(".s-end")).toContainText("The computer found a way to do it");
  });

  test("tells the same things without 3D", async ({ page }, info) => {
    await page.addInitScript(() => {
      const real = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string, ...rest: any[]) {
        return kind.startsWith("webgl") ? null : (real as any).call(this, kind, ...rest);
      } as typeof real;
    });
    // three reports the context it could not get before the page falls back
    await retrieve(page, info);
    await expect(page.locator("#story.no3d")).toBeVisible();
    await expect(page.locator("#story canvas")).toHaveCount(0);
    for (const n of [0, 1, 2, 3, 4, 5]) await expect(card(page, n).locator(".s-card")).toBeVisible();
    await expect(card(page, 1).locator(".s-end")).toHaveText("1.70 m tall. The computer found a way to do it in today’s kitchen.");
    await expect(page.getByRole("button", { name: "See this in the room" })).toBeHidden();
    await person(page, 2).click();
    await expect(chosen(page)).toContainText("open the door");
    problems = problems.filter((p) => !/WebGL/i.test(p));
  });

  test("keeps the studio behind the technical details button and its address", async ({ page }, info) => {
    const url = await retrieve(page, info);
    await expect(page.locator("#view3d canvas")).toHaveCount(0); // not made until asked for
    const toggle = page.getByRole("button", { name: "Show the technical details" });
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await toggle.click();
    await expect(page.locator("#header")).toContainText("SIMULATED ·");
    await expect(inspector(page)).toBeVisible();
    await expect.poll(() => drawn(page)).toBeGreaterThan(1000);
    await expect(page.locator(".skip")).toHaveAttribute("href", "#inspector");
    await page.getByRole("button", { name: "Hide the technical details" }).click();
    await expect(inspector(page)).toBeHidden();
    await page.goto("about:blank");
    await open(page, `${url}#technical`);
    await expect(inspector(page)).toBeVisible();
    await expect.poll(() => drawn(page)).toBeGreaterThan(1000);
  });

  test("fits narrow screens and has no detectable accessibility violations", async ({ page }, info) => {
    await retrieve(page, info);
    const violations = async () => (await new AxeBuilder({ page }).analyze())
      .violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
    expect(await violations()).toEqual([]);
    for (const width of [1440, 700, 390]) {
      await page.setViewportSize({ width, height: 844 });
      for (const n of [0, 2, 6]) {
        await chapter(page, n);
        expect(await scrollWidth(page), `chapter ${n} at ${width} px`).toBeLessThanOrEqual(width);
      }
      expect(await violations(), `the room at ${width} px`).toEqual([]);
    }
  });

  test("other runs open straight to the studio", async ({ page }, info) => {
    for (const url of [ANALYTIC, INVENTED, MOTION]) {
      await open(page, url);
      await expect(page.locator("#plain")).toHaveCount(0);
      await expect(page.locator("#header")).toBeVisible();
    }
    const path = info.outputPath("simulated.html");
    execFileSync("uv", ["run", "python", "-m", "tests.browser.invented", path, "--simulated"], { cwd: ROOT });
    await open(page, pathToFileURL(path).href);
    await expect(page.locator("#plain")).toHaveCount(0);
    await expect(inspector(page)).toBeVisible();
  });
});

// The drawn body must stand on the stored joints. Stored points here are built from the body's own
// segment lengths, with the held thing a knuckle's length from the wrist, as the engine has it.
test("lands the drawn hand within 2 cm of the stored hand", () => {
  const { joint_names: names, parents } = JSON.parse(readFileSync(join(ROOT, "studio/assets/people.json"), "utf8"));
  const at = (name: string): [number, number, number] => {
    const left = name.startsWith("left_"), part = name.replace(/^(right|left)_/, "");
    const [, finger, step] = /^hand_(\w+?)_(\d)$/.exec(part) ?? [];
    const spread = { thumb: -0.04, index: -0.022, middle: 0, ring: 0.02, pinky: 0.038 }[finger as "thumb"];
    const spot: Record<string, [number, number, number]> = {
      hips: [0, 0.95, 0], spine_1: [0, 1.05, 0], spine_2: [0, 1.18, 0], spine_3: [0, 1.3, 0], neck: [0, 1.48, 0],
      head: [0, 1.58, 0], shoulder: [0.04, 1.42, 0], arm: [0.18, 1.42, 0], elbow: [0.2, 1.13, 0], hand: [0.21, 0.87, 0],
      leg: [0.09, 0.92, 0], knee: [0.09, 0.5, 0], foot: [0.09, 0.08, 0.02], toe_base: [0.09, 0.02, -0.11],
    };
    const [x, y, z] = finger ? [0.215, 0.87 - 0.09 * (0.6 + 0.3 * Number(step)), spread!]
      : spot[part] ?? [0.03, 1.66, -0.08];
    return [left ? -x : x, y, z];
  };
  const body = skeleton({ names, parents }, names.flatMap(at));
  const rest = (a: string, b: string) => body.at[body.index[b]].distanceTo(body.at[body.index[a]]);
  let seed = 7;
  const random = () => ((seed = (seed * 48271) % 2147483647) / 2147483647) * 2 - 1;
  const step = (from: number[], length: number, towards: number[]) => {
    const d = towards.map((v) => v + 0.5 * random());
    const size = Math.hypot(...d);
    return from.map((v, i) => v + (d[i] / size) * length) as [number, number, number];
  };
  let worst = 0;
  for (let n = 0; n < 200; n++) {
    const points: Record<string, [number, number, number]> = { pelvis: [random(), 0.95, random()] };
    for (const [s, side, sign] of [["r", "right", 1], ["l", "left", -1]] as const) {
      const [px, , pz] = points.pelvis;
      points[`${s}_shoulder`] = [px + sign * 0.18, 1.42 + 0.02 * random(), pz];
      points[`${s}_elbow`] = step(points[`${s}_shoulder`], rest(`${side}_arm`, `${side}_elbow`), [sign * 0.2, random(), -0.6]);
      points[`${s}_wrist`] = step(points[`${s}_elbow`], rest(`${side}_elbow`, `${side}_hand`), [0, random(), -1]);
      points[`${s}_hand`] = step(points[`${s}_wrist`], rest(`${side}_hand`, `${side}_hand_middle_1`), [0, random(), -1]);
      points[`${s}_foot`] = [px + sign * 0.1, 0.08, pz];
    }
    const solved = solve(body, points);
    for (const [s, side] of [["r", "right"], ["l", "left"]] as const) {
      const drawnHand = carried(body, solved, `${side}_hand`, gripRest(body, side));
      worst = Math.max(worst, Math.hypot(...drawnHand.toArray().map((v, i) => v - points[`${s}_hand`][i])));
      for (const [joint, point] of [["arm", "shoulder"], ["elbow", "elbow"], ["hand", "wrist"]]) {
        const p = solved.p[body.index[`${side}_${joint}`]].toArray();
        expect(Math.hypot(...p.map((v, i) => v - points[`${s}_${point}`][i]))).toBeLessThan(1e-6);
      }
    }
    for (const q of solved.q) expect(Number.isFinite(q.x + q.y + q.z + q.w)).toBe(true);
  }
  expect(worst).toBeLessThan(0.02);
});
