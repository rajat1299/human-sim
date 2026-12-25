// The page of a simulated kitchen study in everyday words: a story told in 3D, then the same
// results set out calmly, then the studio behind a "technical details" button, unchanged.
import type { Bundle } from "./bundle";
import { h, svg } from "./dom";
import { visible } from "./logic";
import type { PeopleData } from "./people";
import { Story, type Choice } from "./story";
import {
  STATES, STUCK_STEPS, armAgainstTorso, caption, counts, defaultBody, guesses, headline, hint, incomplete, lead, managedCount,
  noResults, personName, plainName, recommendedDesign, shortestManaged, stateKey, stateOf, stateShort, stature, stuckAt, stuckSaid, today, trialOf, unchecked,
  withWhat, CREDIT, type State,
} from "./words";
import type { Quality } from "./world";

/** A person, `height` pixels tall, drawn so that the state shows without colour. */
function figure(state: State, height: number): SVGElement {
  const tall = height;
  const body = `M7 12.5H13Q17.5 12.5 17.5 17V${tall * 0.56}H15V${tall - 1}H11V${tall * 0.64}H9V${tall - 1}H5V${tall * 0.56}H2.5V17Q2.5 12.5 7 12.5Z`;
  const shapes: SVGElement[] = [svg("circle", { cx: 10, cy: 6, r: 5 }), svg("path", { d: body })];
  if (state === "reach") shapes.push(svg("path", { d: `M1 14L19 ${tall - 4}M19 14L1 ${tall - 4}`, class: "p-cross" }));
  return svg("svg", { class: `p-figure ${state}`, width: 20, height: tall, viewBox: `0 0 20 ${tall}`,
    "aria-hidden": "true", focusable: "false" }, ...shapes);
}

/** Resolves once the first frame is on screen, or once it is clear there will be none. */
export function showPlain(bundle: Bundle, people: PeopleData | null, openStudio: () => void): Promise<void> {
  const base = today(bundle);
  const bodies = bundle.bodies.length;
  const choice: Choice = { design: recommendedDesign(bundle) ?? base, body: defaultBody(bundle), u: 1 };
  const story = new Story(bundle, choice, () => update());

  // --- Picker ---
  const rows = bundle.designs.map((d, i) => {
    const tally = counts(bundle, d.id);
    const present = STATES.filter((s) => tally[s]);
    const input = h("input", { type: "radio", name: "plain-kitchen", checked: d === choice.design,
      "aria-labelledby": `p-name-${i} p-count-${i}`, "aria-describedby": `p-all-${i}`,
      onchange: () => story.choose({ design: d, u: 1 }) });
    const all = present.map((s) => `${tally[s]} ${stateShort(bundle, s, d.id)}`).join(", ");
    return h("label", { className: "p-row" }, input,
      h("span", { className: "p-name", id: `p-name-${i}` }, plainName(d.edits_m)),
      h("span", { className: "p-bar", title: all, "aria-hidden": "true" }, present.map((s) => {
        const part = h("span", { className: `p-part ${s}` });
        part.style.flexGrow = String(tally[s]);
        return part;
      })),
      h("span", { className: "p-count", id: `p-count-${i}` }, noResults(bundle, d.id) ? managedCount(bundle, d.id)
        : [h("strong", {}, `${tally.managed} of ${bodies}`), " managed it"]),
      h("span", { className: "p-hidden", id: `p-all-${i}` }, all));
  });
  const missing = bundle.designs.some((d) => counts(bundle, d.id).none);
  const key = h("ul", { className: "p-key", "aria-label": "Key" },
    STATES.filter((s) => s !== "none" || missing).map((s) =>
      h("li", {}, figure(s, 30), h("span", { className: `p-swatch p-part ${s}` }), h("span", {}, stateKey(bundle, s)))));

  // --- People ---
  const sorted = [...bundle.bodies].sort((a, b) => stature(bundle, a.id) - stature(bundle, b.id));
  const buttons = sorted.map((b) =>
    h("button", { type: "button", className: "p-person", "data-body": b.id,
      onclick: () => story.choose({ body: b.id, u: 1 }) }));
  const tally = h("p", { className: "p-tally" });
  const chosen = h("p", { className: "p-chosen" });
  // The one place a choice is announced from, wherever on the page it was made.
  const said = h("p", { className: "p-hidden", role: "status" });
  const see = h("button", { type: "button", className: "p-see", onclick: () => story.visit() }, "See this in the room");

  function update(announce = true): void {
    const { design, body } = choice;
    for (const [i, row] of rows.entries()) row.querySelector("input")!.checked = bundle.designs[i] === design;
    const now = counts(bundle, design.id);
    const all = STATES.filter((s) => now[s]).map((s) => `${now[s]} ${stateShort(bundle, s, design.id)}`).join(", ");
    const where = design === base ? "In today’s kitchen" : `With ${withWhat(design.edits_m)}`;
    tally.textContent = `${where}: ${all}. Choose a person to hear about them.`;
    const about = caption(bundle, design.id, body);
    chosen.textContent = about;
    if (announce && said.textContent !== about) said.textContent = about;
    for (const button of buttons) {
      const id = button.dataset.body!;
      const is = stateOf(trialOf(bundle, design.id, id));
      button.setAttribute("aria-pressed", String(id === body));
      button.setAttribute("aria-label", `${personName(bundle, id)}, ${stature(bundle, id).toFixed(2)} m, ${stateShort(bundle, is, design.id, id)}`);
      button.title = button.getAttribute("aria-label")!;
      button.replaceChildren(figure(is, Math.round(stature(bundle, id) * 52)));
    }
  }

  // --- What it means ---
  const stuck = bundle.bodies.flatMap((b) => {
    const trial = trialOf(bundle, base.id, b.id);
    return stateOf(trial) === "unsure" ? [stuckAt(trial!)] : [];
  });
  const where: [string, number][] = [
    ...STUCK_STEPS.map(([step, label]): [string, number] => [label, stuck.filter((s) => s === step).length]),
    ...(["rest", "unrecorded"] as const).map((step): [string, number] => [
      step === "rest" ? "Making a movement that met every check" : "Not recorded",
      stuck.filter((s) => s === step).length]).filter(([, n]) => n),
  ];
  const arm = armAgainstTorso(bundle);
  const assumed = guesses(bundle);
  const skipped = unchecked(bundle);
  const means = h("section", { className: "p-means", "aria-labelledby": "p-means-title" },
    h("h2", { id: "p-means-title" }, "What this means"),
    h("div", { className: "p-blocks" },
      h("div", {}, h("h3", {}, "It’s a hint, not an answer"), hint(bundle).map((line) => h("p", {}, line))),
      stuck.length > 0 && h("div", {},
        h("h3", {}, stuck.length * 2 > bodies ? "Why so many “not sure”" : "Why some are “not sure”"),
        // where all stopped at one place, a sentence says it better than a chart
        new Set(stuck).size === 1
          ? h("p", {}, `In today’s kitchen, ${stuck.length} of ${bodies} ${stuck.length === 1 ? "is" : "are"} not sure. For ${
            stuck.length === 1 ? "that one" : "all of them"}, the computer ${stuckSaid(stuck[0])}.`)
          : [h("p", {}, `In today’s kitchen, ${stuck.length} of ${bodies} are not sure. Here is where the computer got stuck.`),
            h("ul", { className: "p-stuck" }, where.map(([label, n]) => {
              const bar = h("span", { className: "p-stuck-bar p-part unsure", "aria-hidden": "true" });
              bar.style.width = `${(n / stuck.length) * 100}%`;
              return h("li", {}, h("span", {}, label), h("strong", {}, String(n)), bar);
            }))],
        arm > 0 && h("p", {}, `For ${arm} of them the computer’s simple body shape can’t tell arm from torso, so it could never say yes.`),
        h("p", {}, "Not sure does not mean they can’t.")),
      (assumed.length > 0 || skipped.length > 0) && h("div", {},
        h("h3", {}, "What we didn’t check"),
        h("ul", { className: "p-skipped" }, skipped.map((item) => h("li", {}, item))),
        assumed.map((line) => h("p", {}, line)))));

  // --- Technical details ---
  const technical = h("div", { id: "technical", hidden: true });
  const header = document.getElementById("header")!;
  const skip = document.querySelector<HTMLAnchorElement>(".skip")!;
  const toStudio = [skip.getAttribute("href")!, skip.textContent!] as const;
  const toggle = h("button", { type: "button", className: "p-toggle", "aria-controls": "technical",
    onclick: () => reveal(Boolean(technical.hidden)) });
  function reveal(open: boolean): void {
    technical.hidden = !open;
    toggle.textContent = open ? "Hide the technical details" : "Show the technical details";
    toggle.setAttribute("aria-expanded", String(open));
    // The skip link must lead to something on screen, and there is one main region at a time.
    const [href, text] = open ? toStudio : ["#results", "Skip to the results"];
    skip.setAttribute("href", href);
    skip.textContent = text;
    if (open) openStudio();
    if (open) page.removeAttribute("role");
    else page.setAttribute("role", "main");
  }

  const run = bundle.run;
  const page = h("div", { id: "plain", tabIndex: -1 },
    h("p", { className: "p-label" }, "Computer simulation. Not tested on real people."),
    story.element,
    h("div", { id: "results", tabIndex: -1 }, h("div", { className: "p-wrap" },
      h("h2", { className: "p-verdict" }, headline(bundle)),
      h("p", { className: "p-lead" }, lead(bundle)),
      !run.verified && h("p", { className: "p-warning" }, "The results in this file have not been double-checked."),
      Boolean(incomplete(bundle)) && h("p", { className: "p-warning" }, incomplete(bundle)),
      Boolean(run.notice) && h("p", { className: "p-warning" }, `This file also carries a warning: ${visible(run.notice!)}`),
      h("div", { className: "p-exhibit" },
        h("div", { className: "p-pick" }, h("fieldset", {}, h("legend", {}, "Pick a kitchen"), rows), key),
        h("section", { className: "p-people", "aria-labelledby": "p-people-title" },
          h("h2", { id: "p-people-title" }, `The ${bodies} people, shortest to tallest`),
          tally,
          h("div", { className: "p-line", role: "group", "aria-label": "People, shortest to tallest" }, buttons),
          chosen,
          said,
          see,
          h("p", { className: "p-shortest" }, shortestManaged(bundle)))),
      means,
      h("div", { className: "p-more" }, toggle,
        h("p", {}, "Every check, measurement and download behind these results, for anyone who wants to inspect them.")),
      h("p", { className: "p-credit" }, CREDIT))));

  header.before(page, technical);
  technical.append(header, document.querySelector("main")!);
  reveal(false);

  update(false);

  const fromAddress = () => {
    if (location.hash !== "#technical") return;
    reveal(true);
    technical.scrollIntoView();
  };
  addEventListener("hashchange", fromAddress);

  // The words are on screen before any 3D is built.
  return new Promise((done) => requestAnimationFrame(() => setTimeout(() => {
    const asked = new URLSearchParams(location.search).get("quality");
    try {
      story.start3d(people, ["high", "medium", "low"].includes(asked ?? "") ? (asked as Quality) : null);
    } catch (error) {
      console.warn("no 3D:", error);
      story.element.classList.add("no3d");
    }
    fromAddress();
    done();
  })));
}
