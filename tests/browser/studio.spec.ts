import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { formatValue, ownSearch, shownText, simulatedRun } from "../../studio/src/logic";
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
