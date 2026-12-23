import type { Attempt, Bundle, Check, Design1 as Design, Experiment, Trial } from "./bundle";
import {
  BADGE, REASONS, STATUSES, changedChecks, findTrial, formatValue, measuresOf, nearestIndex,
  ordered, pairings, staleDesigns, statusFor, unpaired, unrunDesigns, unusable, violations,
  type Pairing, type Shown,
} from "./logic";
import { COLORS, METRES_PER_NEWTON, View, type Preset } from "./view";

const read = (id: string) => JSON.parse(document.getElementById(id)!.textContent!);
const bundle: Bundle = read("bundle-data");
const csv: string = read("csv-data");
const offline = location.protocol === "file:";

const policies = [...new Set(bundle.trials.map((t) => t.policy))];
const measures = measuresOf(bundle);
const groups = [...new Set(bundle.bodies.flatMap((b) => Object.entries(b.groups ?? {}).map(([k, v]) => `${k}=${v}`)))].sort();
const LIST_LIMIT = 50;
const first = bundle.designs[0].id;

const state = {
  design: first,
  body: bundle.bodies[0].id,
  policy: policies[0] ?? "",
  baseline: first,
  candidate: bundle.designs[1]?.id ?? first,
  measure: measures[0] ?? "outcome",
  group: "",
  filter: null as null | { label: string; bodies: string[] },
  attempt: null as string | null,
  check: null as string | null,
  frame: 0,
  overlay: false,
  lines: true,
  forces: true,
  surface: false,
  section: false,
  draft: bundle.experiment ? structuredClone(bundle.experiment) : null as Experiment | null,
  overrides: new Map<string, { node: string; field: string; value: string }>(),
  validation: "",
  jsonError: "",
  jsonText: null as string | null, // typed but not applied
  jsonOpen: false,
  newDesign: { id: "", variable: "", delta: "" },
  canRun: false,
  running: false,
  eye: "middle" as "middle" | "left" | "right",
};

// --- DOM helpers: text is always set as text, never parsed as HTML. ---

type Child = Node | string | null | false | undefined;

function h<K extends keyof HTMLElementTagNameMap>(
  tag: K, props: Record<string, unknown> = {}, ...children: (Child | Child[])[]
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === false) continue;
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value as EventListener);
    else if (name in element && !name.startsWith("aria-")) Object.assign(element, { [name]: value });
    else element.setAttribute(name, String(value));
  }
  element.append(...children.flat().filter((c): c is Node | string => Boolean(c)));
  return element;
}

const words = (name: string) => name.replaceAll("_", " ");
const $ = (id: string) => document.getElementById(id)!;
const fill = (id: string, ...children: (Child | Child[])[]) =>
  $(id).replaceChildren(...children.flat().filter((c): c is Node | string => Boolean(c)));
const announce = (text: string) => { $("announce").textContent = text; };

function badge(status: Shown | null | undefined): HTMLElement {
  const kind = status ?? "missing";
  return h("span", { className: `status ${kind}`, title: BADGE[kind].meaning }, `${BADGE[kind].symbol} ${BADGE[kind].word}`);
}

function table(caption: string, head: string[], rows: (Child | Child[])[][], props: Record<string, unknown> = {}): HTMLElement {
  return h("div", { className: "scroll" }, h("table", props,
    h("caption", {}, caption),
    h("thead", {}, h("tr", {}, head.map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, rows.map((cells) => h("tr", {}, cells.map((c) => h("td", {}, c)))))));
}

function select(label: string, key: string, options: [string, string][], value: string, onchange: (v: string) => void): HTMLElement {
  const control = h("select", { "data-key": key, onchange: () => onchange(control.value) },
    options.map(([v, text]) => h("option", { value: v }, text)));
  control.value = value;
  return h("label", {}, `${label} `, control);
}

function download(name: string, type: string, text: string): void {
  const url = URL.createObjectURL(new Blob([text], { type }));
  h("a", { href: url, download: name }).click();
  URL.revokeObjectURL(url);
}

/** Text stored in an unconfirmed run is that run's claim, not the studio's. */
const attributed = (text: string) => (bundle.run.verified ? text : `Claimed by this run, not confirmed: ${text}`);

/** A file the engine did not check can only claim a validated scope. */
const claimed = (validity: string) => (!bundle.run.verified && validity === "validated" ? "claimed validated" : validity);

// --- Current selection ---

const design = (id: string): Design => bundle.designs.find((d) => d.id === id)!;
const stale = () => staleDesigns(bundle, state.draft, state.overrides.size);
const current = (): Trial | undefined => findTrial(bundle, state.design, state.body, state.policy);

/** The trial's own checks plus the violations stored for the attempt on screen. */
const checksOf = (trial: Trial | undefined, attempt: Attempt | undefined): Check[] =>
  [...(trial?.checks ?? []), ...(attempt?.checks ?? [])];

function attemptOf(trial: Trial | undefined, preferred: string | null): Attempt | undefined {
  const attempts = trial?.attempts ?? [];
  return attempts.find((a) => a.id === preferred) ?? attempts.find((a) => a.id === trial?.witness) ?? attempts[0];
}

const view = new View($("view3d"), $("viewplan"));

function set(change: Partial<typeof state>): void {
  Object.assign(state, change);
  render();
}

function chooseDesign(id: string): void {
  set({ design: id, attempt: null, check: null, frame: 0, ...(id !== state.baseline ? { candidate: id, filter: null } : {}) });
}

// --- Panels ---

function renderHeader(): void {
  const outdated = stale();
  const expected = bundle.designs.length * bundle.bodies.length * policies.length;
  const provisional = bundle.trials.filter((t) => t.validity === "provisional").length;
  fill("header",
    h("h1", {}, bundle.run.title),
    bundle.run.fixture_label && h("p", { className: "banner", role: "note" }, `FIXTURE · ${bundle.run.fixture_label}`),
    !bundle.run.verified && h("p", { className: "banner", role: "note" },
      "UNVERIFIED · The engine did not confirm this run. Treat its statuses and text as claims."),
    bundle.run.notice && h("p", { className: "banner", role: "note" }, `UNRESOLVED · ${bundle.run.notice}`),
    (!bundle.run.complete || bundle.trials.length < expected) && h("p", { className: "banner", role: "note" },
      bundle.trials.length < expected
        ? `INCOMPLETE RUN · ${bundle.trials.length} of ${expected} design, body and policy trials are stored.`
        : `INCOMPLETE RUN · All ${expected} assignments are listed, but the run did not produce results for them.`),
    provisional > 0 && h("p", { className: "banner", role: "note" }, `PROVISIONAL · ${provisional} of ${bundle.trials.length} trials have no validated scope.`),
    outdated.size > 0 && h("p", { className: "banner stale", role: "alert" },
      `STALE · The draft no longer matches what is shown. Results for ${[...outdated].join(", ")} are hidden from the scene and comparison until a matching run.`),
    unrunDesigns(bundle, state.draft).length > 0 && h("p", { className: "banner", role: "note" },
      `NOT RUN · ${unrunDesigns(bundle, state.draft).join(", ")}: in the draft only, with no results.`),
    h("p", { className: "muted" }, "Results hold only under the listed model, bodies and task assumptions. Not a certification, accessibility, safety or medical conclusion."));
}

function renderSelectors(): void {
  const trialStatus = (body: string) => {
    const trial = findTrial(bundle, state.design, body, state.policy);
    return stale().has(state.design) ? "stale" : statusFor(trial, state.measure);
  };
  const shown = state.filter?.bodies ?? bundle.bodies.map((b) => b.id);
  const listed = new Set(shown.slice(0, LIST_LIMIT));
  if (shown.includes(state.body)) listed.add(state.body);
  fill("selectors",
    h("fieldset", {}, h("legend", {}, "Design"), bundle.designs.map((d) =>
      h("label", { className: "choice" },
        h("input", { type: "radio", name: "design", "data-key": `design-${d.id}`, checked: d.id === state.design, onchange: () => chooseDesign(d.id) }),
        h("span", {}, d.label, stale().has(d.id) && h("span", { className: "status stale" }, " ↻ stale"))))),
    policies.length > 1 && h("p", {}, select("Policy", "policy", policies.map((p) => [p, p]), state.policy,
      (policy) => set({ policy, filter: null, attempt: null, check: null, frame: 0 }))),
    h("fieldset", {}, h("legend", {}, `Bodies (${shown.length} of ${bundle.bodies.length})`),
      state.filter && h("p", {}, `Filter: ${state.filter.label} `,
        h("button", { type: "button", "data-key": "clear-filter", onclick: () => set({ filter: null }) }, "Clear filter")),
      shown.length > LIST_LIMIT && h("p", { className: "muted" }, `Listing ${listed.size} of ${shown.length}. Filter with the comparison cells.`),
      bundle.bodies.filter((b) => listed.has(b.id)).map((b) =>
        h("label", { className: "choice" },
          h("input", { type: "radio", name: "body", "data-key": `body-${b.id}`, checked: b.id === state.body,
            onchange: () => set({ body: b.id, attempt: null, check: null, frame: 0 }) }),
          h("span", {}, b.label, " ", badge(trialStatus(b.id)))))),
    h("p", { className: "muted" }, `Body marks show: ${words(state.measure)}.`));
}

const bothEyes = () => {
  const body = bundle.bodies.find((b) => b.id === state.body);
  return Boolean(body?.left_eye && body.right_eye);
};

/** Why the baseline cannot be laid over the current design, or "". */
function overlayBlocked(): string {
  if (state.design === state.baseline) return "viewing the baseline";
  if (stale().has(state.baseline) || stale().has(state.design)) return "stale";
  return unpaired(bundle, state.baseline, state.design, state.policy) ? "not paired" : "";
}

function renderViewControls(): void {
  const attempt = attemptOf(current(), state.attempt);
  const toggle = (label: string, key: "overlay" | "lines" | "forces" | "surface" | "section", disabled = false, why = "") =>
    h("label", { title: why },
      h("input", { type: "checkbox", "data-key": `toggle-${key}`, checked: state[key] && !disabled, disabled,
        onchange: () => set({ [key]: !state[key] }) }),
      ` ${label}`, disabled && why ? h("span", { className: "muted" }, ` (${why})`) : null);
  const preset = (p: Preset, label: string) =>
    h("button", { type: "button", "data-key": `preset-${p}`, "aria-pressed": String(view.preset === p),
      disabled: !view.available || (p === "eye" && !view.hasEye),
      onclick: () => { view.setPreset(p); render(); } }, label);
  fill("view-controls",
    h("span", { role: "group", "aria-label": "Camera" },
      preset("cutaway", "Three-quarter"), preset("side", "Side"), preset("front", "Front"), preset("eye", "Eye view")),
    toggle("Cut at body plane", "section", !bundle.bodies.find((b) => b.id === state.body)?.shoulder, "no body position"),
    bothEyes() && select("Eye view from", "eye", [["middle", "between the eyes"], ["left", "left eye"], ["right", "right eye"]], state.eye,
      (eye) => { set({ eye: eye as typeof state.eye }); if (view.preset === "eye") view.setPreset("eye"); }),
    toggle(`Overlay ${design(state.baseline).label}`, "overlay", Boolean(overlayBlocked()), overlayBlocked()),
    toggle("Sight and reach lines", "lines"),
    toggle("Forces", "forces", !attempt?.frames.some((f) => f.forces?.length), "none stored"),
    toggle("Stored surface", "surface", !attempt?.surface, "none stored; showing reduced rig"));
  const roles = [...new Set(design(state.design).scene.map((n) => n.role))];
  const keys: [string, number][] = [
    ...(attempt?.bones.length ? [["rig", COLORS.rig] as [string, number]] : []),
    ...roles.map((role): [string, number] => [words(role), COLORS[role] ?? COLORS.other]),
    ...(state.overlay && !overlayBlocked() ? [["overlay (dashed)", COLORS.ghost] as [string, number]] : [])];
  fill("legend",
    keys.map(([name, color]) => {
      const swatch = h("span", { className: "swatch" });
      swatch.style.background = `#${color.toString(16).padStart(6, "0")}`;
      return h("li", {}, swatch, name);
    }),
    state.lines && current()?.checks.some((c) => c.lines?.length) &&
      h("li", {}, "dashed: line of sight (teal), shoulder to target (black), straight-arm reach (blue circle)"),
    attempt?.frames.some((f) => f.forces?.length) && h("li", {}, `force arrows: ${METRES_PER_NEWTON * 1000} mm per newton`),
    [...STATUSES, "missing" as const].map((s) => h("li", {}, badge(s), ` ${BADGE[s].meaning}`)));
}

/** Everything that changes while scrubbing. The slider itself is left in place. */
function renderFrame(): void {
  const trial = current();
  const outdated = stale().has(state.design);
  const attempt = attemptOf(trial, state.attempt);
  const frames = attempt?.frames ?? [];
  state.frame = Math.min(state.frame, Math.max(frames.length - 1, 0));
  const frame = frames[state.frame];
  const t = frame?.t ?? 0;
  const active = (c: Check) => !c.interval || (c.interval[0] - 1e-9 <= t && t <= c.interval[1] + 1e-9);
  const checks = outdated ? [] : checksOf(trial, attempt).filter(active);
  const chosen = checks.find((c) => c.id === state.check);
  const ghostTrial = findTrial(bundle, state.baseline, state.body, state.policy);
  const ghostAttempt = attemptOf(ghostTrial, null);
  const overlay = state.overlay && state.design !== state.baseline && !overlayBlocked();
  const selected = bundle.bodies.find((b) => b.id === state.body);
  view.update({
    design: design(state.design),
    ghost: overlay ? {
      design: design(state.baseline), attempt: ghostAttempt,
      frame: ghostAttempt?.frames[nearestIndex(ghostAttempt.frames.map((f) => f.t), t)],
      boundaries: state.lines ? (ghostTrial?.checks ?? []).flatMap((c) => (c.boundary ? [c.boundary] : [])) : [],
    } : undefined,
    body: selected,
    attempt: outdated ? undefined : attempt,
    frame: outdated ? undefined : frame,
    lines: state.lines ? checks.flatMap((c) => (c.lines ?? []).map((l) => (
      { start: l.start, end: l.end, color: c.category === "visibility" ? COLORS.sight : COLORS.line }))) : [],
    boundaries: state.lines ? checks.flatMap((c) => (c.boundary ? [c.boundary] : [])) : [],
    markers: checks.flatMap((c) => c.markers ?? []),
    eye: (bothEyes() && state.eye !== "middle" ? selected?.[`${state.eye}_eye`] : selected?.eye) ?? undefined,
    sweep: (trial?.attempts ?? []).flatMap((a) => a.frames),
    highlight: new Set([...(chosen?.ids ?? []), ...checks.filter((c) => c.status === "fail" && c.interval).flatMap((c) => c.ids ?? [])]),
    showSurface: state.surface,
    showForces: state.forces,
    section: state.section,
  });
  const readout = document.getElementById("time-readout");
  if (readout) readout.textContent = `t = ${t.toFixed(2)} s · frame ${state.frame + 1} of ${frames.length}`;
  document.getElementById("time-slider")?.setAttribute("aria-valuetext", `${t.toFixed(2)} seconds`);
  renderTables();
}

let playing: number | undefined;
function stop(): void {
  clearInterval(playing);
  playing = undefined;
}

function renderTimeline(): void {
  const trial = current();
  const attempt = stale().has(state.design) ? undefined : attemptOf(trial, state.attempt);
  const frames = attempt?.frames ?? [];
  const found = stale().has(state.design) ? [] : violations(checksOf(trial, attempt));
  const approach = attempt?.checks?.find((c) => c.predicate === "closest_approach");
  const times = frames.map((f) => f.t);
  const jump = (check: Check) => {
    stop();
    set({ frame: nearestIndex(times, check.interval![0]), check: check.id });
    announce(`Showing ${words(check.predicate)} at ${check.interval![0].toFixed(2)} seconds`);
  };
  const slider = h("input", { type: "range", id: "time-slider", "data-key": "time", min: "0", max: String(frames.length - 1), step: "1",
    "aria-label": "Time in trajectory", oninput: () => { stop(); state.frame = Number(slider.value); renderFrame(); } });
  slider.value = String(state.frame);
  const play = h("button", { type: "button", "data-key": "play", onclick: () => {
    if (playing !== undefined) { stop(); render(); return; }
    if (state.frame >= frames.length - 1) state.frame = 0;
    playing = window.setInterval(() => {
      if (state.frame >= frames.length - 1) { stop(); render(); return; }
      state.frame += 1;
      slider.value = String(state.frame);
      renderFrame();
    }, 200);
    play.textContent = "Pause";
    renderFrame();
  } }, playing === undefined ? "Play" : "Pause");

  const actions = bundle.experiment?.actions ?? [];
  fill("timeline",
    h("h3", {}, "Timeline"),
    frames.length > 1
      ? h("div", { className: "toolbar" }, play, slider, h("span", { id: "time-readout" }))
      : h("p", { className: "muted" }, stale().has(state.design)
        ? "Hidden: the draft no longer matches this result."
        : attempt
        ? "No trajectory stored: this result is one static endpoint pose. Path, grasp and timing were not assessed."
        : "No pose or trajectory is stored for this trial."),
    found.length > 0 && h("div", { className: "toolbar" },
      h("button", { type: "button", "data-key": "earliest", onclick: () => jump(found[0]) },
        `First stored violation (${found[0].interval![0].toFixed(2)} s)`),
      h("button", { type: "button", "data-key": "nearest", disabled: !found.some((c) => c.category === "clearance"),
        onclick: () => {
          const clashes = found.filter((c) => c.category === "clearance");
          const t = frames[state.frame]?.t ?? 0;
          jump(clashes[nearestIndex(clashes.map((c) => c.interval![0]), t)]);
        } }, "Nearest collision"),
      h("span", { className: "muted" }, "Times are where the engine recorded each violation, which can be after first contact.")),
    approach && h("div", { className: "toolbar" },
      h("button", { type: "button", "data-key": "approach", onclick: () => jump(approach) },
        `Closest approach (${approach.interval![0].toFixed(2)} s)`)),
    actions.length > 0 && table(bundle.run.experiment_ran
      ? "Task steps from experiment.json. A step has a result only if the run stored one."
      : "Task steps from experiment.json, which has not been run.",
      ["Step", "Operation", "After", "Result"],
      actions.map((a) => {
        const check = trial?.checks.find((c) => c.predicate === `action:${a.id}`);
        return [a.id, `${words(a.op)} ${a.target}`, a.after.join(", ") || "start",
          check ? badge(stale().has(state.design) ? "stale" : check.status) : "not executed in this run"];
      })));
}

/** Words for the margin, only where the stored status and margin agree on what they mean. */
function headline(check: Check): string {
  if (check.margin === null || check.margin === undefined) return "";
  const size = formatValue(Math.abs(check.margin), check.unit);
  if (check.status === "pass") {
    if (check.margin < 0) return `Stored as pass, ${size} past the limit; the run's tolerance may allow this`;
    return check.category === "reach" ? `Spare reach ${size}` : `Within the limit by ${size}`;
  }
  if (check.status !== "fail" || check.margin >= 0) return "";
  if (check.category === "reach") return `Shortfall ${size}`;
  return check.category === "clearance" ? `Short of the required clearance by ${size}` : `Over the limit by ${size}`;
}

function renderInspector(): void {
  const trial = current();
  const body = bundle.bodies.find((b) => b.id === state.body)!;
  const outdated = stale().has(state.design);
  const intro = h("p", {}, h("strong", {}, design(state.design).label), ` · ${body.label} · policy ${state.policy}`);
  if (!trial) {
    fill("inspector-body", intro, h("p", {}, badge("missing"), " No trial is stored for this combination."));
    return;
  }
  const attempt = attemptOf(trial, state.attempt);
  const all = checksOf(trial, attempt);
  const chosen = all.find((c) => c.id === state.check) ?? all.find((c) => c.status !== "pass") ?? all[0];
  const number = (check: Check, value: number | null | undefined) =>
    value === null || value === undefined ? "—" : h("button", {
      type: "button", className: "link value", "data-key": `value-${check.id}-${value}`, "aria-label": `${formatValue(value, check.unit)}, from check ${check.id}`,
      onclick: () => set({ check: check.id }),
    }, formatValue(value, check.unit));
  const notComparable = stale().has(state.baseline) ? "the baseline is stale"
    : unpaired(bundle, state.baseline, state.design, state.policy) ? "the two were not run on the same draws" : "";
  const changes = state.design === state.baseline || notComparable ? [] :
    changedChecks(findTrial(bundle, state.baseline, state.body, state.policy), trial);

  const detail = chosen && h("section", { "aria-label": `Check ${chosen.id}`, id: "check-detail" },
    h("h3", {}, words(chosen.predicate), " ", badge(outdated ? "stale" : chosen.status)),
    !outdated && headline(chosen) && h("p", {}, h("strong", {}, headline(chosen))),
    h("dl", {},
      ([["Reason", chosen.reason && `${chosen.reason}${REASONS[chosen.reason] ? `: ${REASONS[chosen.reason]}` : ""}`],
        ["Measured", chosen.measured !== null && chosen.measured !== undefined && formatValue(chosen.measured, chosen.unit)],
        ["Limit", chosen.threshold !== null && chosen.threshold !== undefined && formatValue(chosen.threshold, chosen.unit)],
        ["Signed margin", chosen.margin !== null && chosen.margin !== undefined && formatValue(chosen.margin, chosen.unit)],
        ["Interval", chosen.interval && `${chosen.interval[0]}–${chosen.interval[1]} s`],
        ["Elements", chosen.ids?.join(", ")],
        ["Check", chosen.id], ["Source", chosen.source], ["Evidence", chosen.evidence],
      ] as const).flatMap(([term, value]) => (value ? [h("dt", {}, term), h("dd", {}, value)] : []))));

  fill("inspector-body",
    intro,
    h("p", {}, "Trial outcome: ", badge(outdated ? "stale" : trial.status), ` · ${claimed(trial.validity)}`,
      !trial.status && h("span", { className: "muted" }, " (only the separate checks below were run)")),
    outdated && h("p", { className: "banner stale" }, "These stored values were computed for an earlier draft."),
    (trial.unresolved?.length ?? 0) > 0 && h("div", { className: "banner" }, "Unresolved:", h("ul", {}, trial.unresolved!.map((u) => h("li", {}, u)))),
    table("Checks. Select a number to see where it came from.", ["Check", "Result", "Measured", "Limit", "Margin"],
      all.map((c) => [
        h("button", { type: "button", className: "link", "data-key": `check-${c.id}`, "aria-pressed": String(c.id === chosen?.id), onclick: () => set({ check: c.id }) }, words(c.predicate)),
        badge(outdated ? "stale" : c.status), number(c, c.measured), number(c, c.threshold), number(c, c.margin)]),
      { id: "checks-table" }),
    detail,
    !outdated && (attempt?.measures?.length ?? 0) > 0 && h("div", { id: "posture" },
      h("h3", {}, "Posture"),
      h("dl", {}, attempt!.measures!.flatMap((m) => [h("dt", {}, m.label), h("dd", { title: m.source }, formatValue(m.value, m.unit))])),
      h("p", { className: "muted" }, `Descriptive values from the stored pose (${attempt!.measures![0].source}). Not a comfort or injury score.`)),
    Object.keys(body.measurements_m ?? {}).length > 0 && h("div", {},
      h("h3", {}, "Body inputs"),
      h("dl", {}, Object.entries(body.measurements_m!).flatMap(([name, value]) =>
        [h("dt", {}, name.replaceAll("_", " ")), h("dd", {}, formatValue(value, "m"))])),
      h("p", { className: "muted" }, "Inputs to the run, not results. Input digests are listed under Export and provenance.")),
    (trial.attempts?.length ?? 0) > 0 && h("fieldset", {}, h("legend", {}, "Strategy attempts"),
      trial.attempts!.map((a) => h("label", { className: "choice" },
        h("input", { type: "radio", name: "attempt", "data-key": `attempt-${a.id}`, checked: a.id === attempt?.id,
          onchange: () => { stop(); set({ attempt: a.id, frame: 0 }); } }),
        h("span", {}, `${a.strategy} `, badge(outdated ? "stale" : a.status), a.id === trial.witness ? " · witness" : "", a.reason ? ` · ${a.reason}` : "")))),
    state.design !== state.baseline && !outdated && h("div", { id: "changes" },
      h("h3", {}, `Changed from ${design(state.baseline).label}`),
      notComparable ? h("p", {}, `Not compared: ${notComparable}.`)
      : changes.length
        ? h("ul", {}, changes.map((c, i) => h("li", {}, `${words(c.predicate)}: `, badge(c.from), " → ", badge(c.to),
          i === 0 && ordered(changes) ? " · first changed constraint in time" : "")))
        : h("p", {}, "No stored check changed status."),
      changes.length > 1 && !ordered(changes) && h("p", { className: "muted" }, "The stored results give no order in time between these.")));
}

function renderCompare(): void {
  const options: [string, string][] = bundle.designs.map((d) => [d.id, d.label]);
  const controls = h("div", { className: "toolbar" },
    select("Baseline", "baseline", options, state.baseline, (baseline) => set({ baseline, filter: null })),
    select("Candidate", "candidate", options, state.candidate, (candidate) => set({ candidate, filter: null })),
    select("Table of", "measure", measures.map((m) => [m, words(m)]), state.measure, (measure) => set({ measure, filter: null })),
    groups.length > 0 && select("Group", "group", [["", "all bodies"], ...groups.map((g): [string, string] => [g, g])], state.group,
      (group) => set({ group, filter: null })));
  const outdated = stale();
  if (state.baseline === state.candidate) {
    fill("compare-body", controls, h("p", {}, bundle.designs.length < 2 ? "This run has one design, so there is nothing to pair." : "Choose two different designs."));
    return;
  }
  if (outdated.has(state.baseline) || outdated.has(state.candidate)) {
    fill("compare-body", controls, h("p", { className: "banner stale" }, badge("stale"), " A rerun is needed before these designs can be compared."));
    return;
  }
  if (unpaired(bundle, state.baseline, state.candidate, state.policy)) {
    const why = bundle.comparisons?.find((c) => c.baseline === state.baseline && c.candidate === state.candidate)?.recommendation;
    fill("compare-body", controls, h("p", { className: "banner" }, "NOT PAIRED · These designs were run on different draws, so bodies cannot be matched across them.", why ? ` ${attributed(why)}` : ""));
    return;
  }
  const at = state.group.indexOf("=");
  const [key, value] = [state.group.slice(0, at), state.group.slice(at + 1)];
  const bodies = bundle.bodies.filter((b) => !state.group || b.groups?.[key] === value).map((b) => b.id);
  const rows = pairings(bundle, state.baseline, state.candidate, state.policy, state.measure, bodies);
  const scope = `${bodies.length} saved ${bodies.length === 1 ? "body" : "bodies"}${state.group ? ` in ${state.group}` : ""}`;
  const names = `${design(state.baseline).label} → ${design(state.candidate).label}`;
  const show = (label: string, picked: Pairing[]) => {
    const ids = picked.map((p) => p.body);
    set({ filter: { label, bodies: ids }, ...(ids.length ? { body: ids[0], design: state.candidate, frame: 0, check: null, attempt: null } : {}) });
    announce(`${ids.length} of ${bodies.length} bodies: ${label}`);
  };
  const count = (key: string, label: string, picked: Pairing[]) => {
    const button = h("button", { type: "button", "data-key": key, "aria-label": `${picked.length} of ${bodies.length} bodies, ${label}`,
      disabled: !picked.length, onclick: () => show(label, picked) }, String(picked.length));
    if (picked.length) button.style.background = `rgba(29, 78, 216, ${0.08 + 0.3 * (picked.length / bodies.length)})`;
    return button;
  };

  const matrices = (["validated", "provisional"] as const).flatMap((validity) => {
    const set_ = rows.filter((r) => r.validity === validity);
    if (!set_.length) return [];
    const axis: Shown[] = [...STATUSES, ...(set_.some((r) => r.from === "missing" || r.to === "missing") ? ["missing" as const] : [])];
    return [h("div", { className: "scroll" }, h("table", { className: "heat", id: `matrix-${validity}` },
      h("caption", {}, `${claimed(validity).toUpperCase()} · ${words(state.measure)} · ${names} · ${set_.length} of ${scope}. Rows are the baseline result, columns the candidate.`),
      h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Baseline \\ candidate"), axis.map((s) => h("th", { scope: "col" }, badge(s))))),
      h("tbody", {}, axis.map((from) => h("tr", {}, h("th", { scope: "row" }, badge(from)), axis.map((to) =>
        h("td", {}, count(`cell-${validity}-${from}-${to}`,
          `${claimed(validity)} ${words(state.measure)}: ${BADGE[from].word} → ${BADGE[to].word}`,
          set_.filter((r) => r.from === from && r.to === to)))))))))];
  });

  // Gains and losses for every predicate, so a gain in one never hides a loss in another.
  const summary = measures.flatMap((measure) => {
    const all = pairings(bundle, state.baseline, state.candidate, state.policy, measure, bodies);
    return (["validated", "provisional"] as const).flatMap((validity) => {
      const set_ = all.filter((r) => r.validity === validity);
      if (!set_.length) return [];
      const both = set_.filter((r) => r.from !== "missing" && r.to !== "missing");
      const cell = (name: string, picked: Pairing[]) =>
        count(`sum-${validity}-${measure}-${name}`, `${claimed(validity)} ${words(measure)}: ${name}`, picked);
      return [[`${words(measure)} (${claimed(validity)})`,
        cell("now pass", both.filter((r) => r.from !== "pass" && r.to === "pass")),
        cell("no longer pass", both.filter((r) => r.from === "pass" && r.to !== "pass")),
        cell("unchanged", both.filter((r) => r.from === r.to)),
        cell("unresolved or error", set_.filter((r) => [r.from, r.to].some((s) => s === "unknown" || s === "error"))),
        cell("not assessed", set_.filter((r) => r.from === "missing" || r.to === "missing"))]];
    });
  });

  const stored = bundle.comparisons?.find((c) => c.baseline === state.baseline && c.candidate === state.candidate);
  fill("compare-body",
    controls,
    matrices,
    table(`Every check, ${names}. Denominator: ${scope}.`,
      ["Check", "Now pass (was not)", "No longer pass", "Unchanged", "Either side unknown or error", "Not assessed"], summary, { id: "summary-table", className: "heat" }),
    h("p", { className: "muted" }, "The last two columns can include bodies already counted to their left."),
    h("p", { className: "muted" }, "Counts are of saved synthetic bodies under this model. They are not a share of customers or users."),
    stored?.verdict ? h("p", { id: "verdict" }, attributed(verdictText(stored.verdict, state.baseline))) : null,
    stored?.note ? h("p", { className: "muted" }, attributed(stored.note)) : null,
    stored?.stats?.length ? table(bundle.run.verified ? "Stored statistics" : "Claimed statistics, not confirmed", ["Statistic", "Value", "Source"],
      stored.stats.map((s) => [s.label, `${s.value} ${s.unit}`, s.source])) : h("p", { className: "muted" }, "No paired bounds or intervals are stored for this pair."),
    h("p", { id: "recommendation" }, stored?.recommendation ? attributed(stored.recommendation) : "No recommendation is stored. The studio does not compute one."));
}

function renderTables(): void {
  const scene = design(state.design).scene;
  const xyz = (p: number[]) => p.map((v) => (v * 1000).toFixed(1)).join(", ");
  const extent = (n: (typeof scene)[number]) =>
    n.kind === "box" ? `min ${xyz(n.min)}; max ${xyz(n.max)}`
      : n.kind === "sphere" ? `center ${xyz(n.center)}; radius ${(n.radius * 1000).toFixed(1)}`
      : n.kind === "capsule" ? `from ${xyz(n.start)} to ${xyz(n.end)}; radius ${(n.radius * 1000).toFixed(1)}`
      : `${n.vertices.length} vertices, ${n.faces.length} faces`;
  const attempt = stale().has(state.design) ? undefined : attemptOf(current(), state.attempt);
  const frame = attempt?.frames[state.frame];
  fill("tables-body",
    table("Stored geometry, millimetres (x right, y up, z toward the viewer)", ["Element", "Role", "Shape", "Extent", "Unresolved"],
      scene.map((n) => [n.id, n.role, n.marker ? "point" : n.kind,
        n.marker && n.kind === "sphere" ? `at ${xyz(n.center)} (drawn enlarged)` : extent(n),
        n.unresolved?.map((u) => `${u.field}: ${u.reason}`).join("; ") || "none"])),
    frame && table(`Rig joints at t = ${frame.t.toFixed(2)} s, millimetres`, ["Joint", "Position"],
      Object.entries(frame.joints).map(([name, p]) => [name, xyz(p)])),
    frame?.forces?.length ? table("Contact forces at this time", ["Contact", "Force (N)", "At (mm)"],
      frame.forces.map((f) => [f.label, f.newtons.map((v) => v.toFixed(1)).join(", "), xyz(f.at)])) : null);
}

// --- Authoring: edits a draft. It never changes stored results. ---

const PENDING = "The JSON text has changes that are not applied. Apply it, or reset the draft, first.";

/** Refuse to act on the draft while the text box says something else. */
function pending(): boolean {
  if (state.jsonText === null) return false;
  set({ jsonError: PENDING, jsonOpen: true, validation: "" });
  announce(PENDING);
  return true;
}

function edit(change: (draft: Experiment) => void): void {
  if (pending()) return;
  const draft = structuredClone(state.draft!);
  change(draft);
  set({ draft, filter: null, validation: "", jsonError: "" });
}

function applyJson(text: string): void {
  try {
    const draft = JSON.parse(text) as Experiment;
    const problem = unusable(draft);
    if (problem) throw new Error(problem);
    set({ draft, filter: null, validation: "", jsonError: "", jsonText: null });
    announce("Draft updated. Not yet validated against the contract.");
  } catch (error) {
    set({ jsonText: text, jsonError: `Not applied: ${(error as Error).message}`, jsonOpen: true, validation: "" });
  }
}

async function validate(): Promise<void> {
  if (pending()) return;
  const sent = JSON.stringify(state.draft);
  let message: string;
  try {
    const response = await fetch("/validate", { method: "POST", headers: { "Content-Type": "application/json" }, body: sent });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const result = await response.json();
    message = result.valid ? "Valid under the experiment contract. It has not been run." : `Invalid:\n${result.errors.join("\n")}`;
  } catch (error) {
    message = `Could not validate: ${(error as Error).message}`;
  }
  // The draft may have changed while the request was in flight.
  if (state.jsonText === null && sent === JSON.stringify(state.draft)) {
    set({ validation: message });
    announce(message);
  }
}

// Back after a run restores this page from the browser's cache, still locked.
addEventListener("pageshow", (event) => { if (event.persisted) set({ running: false, validation: "" }); });

async function runDraft(): Promise<void> {
  if (pending()) return;
  // Editing is locked until the stored run opens at its own address, so nothing typed is lost.
  set({ running: true, validation: "Submitted to the service. Waiting for the stored run…" });
  let message: string;
  try {
    const response = await fetch("/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(state.draft) });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const result = await response.json();
    if (result.valid) { location.assign(`/runs/${encodeURIComponent(result.run)}`); return; }
    message = `Not run:\n${result.errors.join("\n")}`;
  } catch (error) {
    message = `Could not run: ${(error as Error).message}`;
  }
  set({ running: false, validation: message });
  announce(message);
}

function renderAuthoring(): void {
  const draft = state.draft;
  const facts = new Map(bundle.designs.flatMap((d) => d.scene.flatMap((n) =>
    (n.unresolved ?? []).map((u) => [`${n.id}.${u.field}`, { node: n.id, ...u }] as const))));
  const overrides = facts.size > 0 && h("fieldset", {}, h("legend", {}, "Ambiguous scene facts"),
    [...facts].map(([key, fact]) => {
      const value = state.overrides.get(key)?.value ?? "";
      const choose = (next: string) => {
        const overrides = new Map(state.overrides);
        if (next) overrides.set(key, { node: fact.node, field: fact.field, value: next });
        else overrides.delete(key);
        set({ overrides, filter: null });
      };
      const text = h("input", { type: "text", value, "data-key": `fact-${key}`, onchange: () => choose(text.value.trim()) });
      return h("p", {}, fact.options?.length
        ? select(`${key} (${fact.reason})`, `fact-${key}`, [["", "unresolved"], ...fact.options.map((o): [string, string] => [o, o])], value, choose)
        : h("label", {}, `${key} (${fact.reason}) `, text));
    }),
    h("button", { type: "button", "data-key": "download-overrides", disabled: !state.overrides.size,
      onclick: () => download("overrides.json", "application/json", JSON.stringify([...state.overrides.values()], null, 2)) }, "Download overrides.json"));
  if (!draft) {
    fill("authoring-body", overrides, h("p", {}, "This run carries no experiment to edit."));
    return;
  }
  const variables = [...new Set([...draft.search.variables, ...draft.designs.flatMap((d) => d.edits_m.map(([v]) => v))])];
  const integer = (label: string, key: string, value: number, apply: (d: Experiment, v: number) => void) => {
    const input = h("input", { type: "number", step: "1", "data-key": key, value: String(value),
      onchange: () => { if (Number.isSafeInteger(input.valueAsNumber)) edit((d) => apply(d, input.valueAsNumber)); } });
    return h("label", {}, `${label} `, input);
  };
  // Half-typed values live in state so that a re-render keeps them.
  const newId = h("input", { type: "text", "data-key": "new-id", "aria-label": "New design id", value: state.newDesign.id,
    oninput: () => { state.newDesign.id = newId.value; } });
  const newVariable = h("select", { "data-key": "new-variable", "aria-label": "Variable to edit",
    onchange: () => { state.newDesign.variable = newVariable.value; } }, variables.map((v) => h("option", { value: v }, v)));
  newVariable.value = state.newDesign.variable || variables[0] || "";
  const newDelta = h("input", { type: "number", "data-key": "new-delta", step: "1", "aria-label": "Change in millimetres",
    value: state.newDesign.delta, oninput: () => { state.newDesign.delta = newDelta.value; } });
  const json = h("textarea", { "data-key": "json", spellcheck: false, "aria-label": "Experiment JSON",
    value: state.jsonText ?? JSON.stringify(draft, null, 2),
    oninput: () => {
      state.jsonText = json.value;
      // Whatever was said about the draft no longer describes this text. No re-render: it would move the caret.
      state.validation = "";
      document.getElementById("validation")?.remove();
      announce("");
    } });
  const details = h("details", { open: state.jsonOpen, ontoggle: () => { state.jsonOpen = details.open; } },
    h("summary", {}, "Full experiment JSON"), json,
    h("button", { type: "button", "data-key": "apply-json", onclick: () => applyJson(json.value) }, "Apply JSON"));

  const form = h("fieldset", { disabled: state.running },
    h("p", { className: "muted" }, "Edits make a draft. Nothing is simulated here, so changed designs are marked stale until a run is supplied.",
      bundle.run.experiment_ran ? "" : " The results on this page did not come from this experiment."),
    table("Design edits, as changes from the base", ["Design", "Variable", "Change (mm)"],
      draft.designs.flatMap((d, i) => (d.edits_m.length ? d.edits_m : [null]).map((entry, j) => {
        if (!entry) return [d.id, "none", "—"];
        const input = h("input", { type: "number", step: "1", "data-key": `edit-${d.id}-${entry[0]}`, "aria-label": `${d.id} ${entry[0]} change in millimetres`,
          value: String(Math.round(entry[1] * 1e6) / 1e3),
          onchange: () => { if (Number.isFinite(input.valueAsNumber)) edit((next) => { next.designs[i].edits_m[j][1] = input.valueAsNumber / 1000; }); } });
        return [d.id, entry[0], input];
      }))),
    h("div", { className: "toolbar" }, "Add design: ", newId, newVariable, newDelta,
      h("button", { type: "button", "data-key": "add-design", onclick: () => {
        const id = newId.value.trim();
        if (!id || !Number.isFinite(newDelta.valueAsNumber) || draft.designs.some((d) => d.id === id)) {
          set({ jsonError: "A new design needs an unused id and a number of millimetres." });
          return;
        }
        const [variable, delta] = [newVariable.value, newDelta.valueAsNumber / 1000];
        state.newDesign = { id: "", variable, delta: "" };
        edit((d) => { d.designs.push({ id, edits_m: [[variable, delta]] }); });
      } }, "Add")),
    h("div", { className: "toolbar" },
      integer("Identities", "identities", draft.population.identities, (d, v) => { d.population.identities = v; }),
      integer("Seed", "seed", draft.seed, (d, v) => { d.seed = v; })),
    details,
    state.jsonError && h("p", { className: "banner stale", role: "alert" }, state.jsonError),
    h("div", { className: "toolbar" },
      h("button", { type: "button", "data-key": "validate", disabled: offline, onclick: () => void validate() }, "Validate against contract"),
      !offline && h("button", { type: "button", "data-key": "run-draft", disabled: !state.canRun || state.overrides.size > 0, onclick: () => void runDraft() }, "Run draft on the service"),
      h("button", { type: "button", "data-key": "download-experiment",
        onclick: () => { if (!pending()) download("experiment.json", "application/json", JSON.stringify(draft, null, 2)); } }, "Download experiment.json"),
      h("button", { type: "button", "data-key": "reset-draft",
        onclick: () => set({ draft: structuredClone(bundle.experiment!), overrides: new Map(), validation: "", jsonError: "", jsonText: null, filter: null }) }, "Reset draft")),
    state.overrides.size > 0 && h("p", { className: "muted" }, "The service does not take scene-fact answers yet, so a draft with answers cannot be run. Download them instead."),
    offline && h("p", { className: "muted" }, "Validation needs the local service; this report was opened from a file."),
    state.validation && h("pre", { id: "validation", role: "status" }, state.validation),
    overrides);
  fill("authoring-body", form);
}

function renderExports(): void {
  const run = bundle.run;
  fill("exports-body",
    h("p", { className: stale().size > 0 ? "banner stale" : "muted" }, "Downloads hold the stored run, not your draft."),
    h("div", { className: "toolbar" },
      h("button", { type: "button", "data-key": "download-run", onclick: () => download(`${run.id}.json`, "application/json", $("bundle-data").textContent!) }, "Download run (JSON)"),
      h("button", { type: "button", "data-key": "download-csv", onclick: () => download(`${run.id}-checks.csv`, "text/csv", csv) }, "Download checks (CSV)"),
      !offline && h("a", { href: `/report/${run.id}.html`, download: `${run.id}.html` }, "Download offline report (HTML)")),
    h("dl", {},
      h("dt", {}, "Run"), h("dd", {}, run.id),
      h("dt", {}, "Produced by"), h("dd", {}, run.source),
      h("dt", {}, "Code revision"), h("dd", {}, run.code_revision)),
    table("Input digests (SHA-256)", ["File", "Digest"],
      Object.entries(run.inputs_sha256).map(([file, digest]) => [file, h("code", {}, digest)])),
    (run.notes?.length ?? 0) > 0 && h("ul", {}, run.notes!.map((n) => h("li", {}, n))));
}

/** The paired verdict is about whole task outcomes, over every policy and body. */
function verdictText(verdict: string, baseline: string): string {
  const said: Record<string, string> = {
    regression: "at least one trial that passed in the baseline is recorded as failing.",
    no_regression: "no trial that passed in the baseline is recorded as lost. A single check can still get worse; see the table above.",
    unresolved: "unresolved. It cannot be ruled out that trials were lost.",
    error: "there were execution errors, so there is no verdict.",
  };
  const passed = bundle.trials.some((t) => t.design === baseline && t.status === "pass");
  return `Paired verdict on task outcomes, across all policies and bodies: ${said[verdict]}${passed ? "" : " No trial is a verified pass in the baseline."}`;
}

/** A record from a separate file: nothing here ran it or can tie it to the run shown. */
function renderSearch(): void {
  const search = bundle.search;
  if (!search) return;
  $("search").hidden = false;
  const edited = (edits: [string, number | string][]) => edits.map(([name, value]) =>
    typeof value === "number" ? `${name} ${value > 0 ? "+" : ""}${value} m` : `${name} = ${value}`).join("; ") || "unedited design";
  // A nonzero loss or change must never round to 0.000.
  const tiny = (v: number) => v !== 0 && Math.abs(v) < 0.0005;
  const share = (v: number) => (tiny(v) ? "under 0.001" : v.toFixed(3));
  const signed = (v: number) => (tiny(v) ? (v < 0 ? "just under 0" : "just over 0") : `${v > 0 ? "+" : ""}${v.toFixed(3)}`);
  const limits = (c: { constraints: Record<string, string> }) =>
    Object.entries(c.constraints).map(([k, v]) => `${words(k)}: ${v}`).join("; ") || "none recorded";
  const heldOut = (c: (typeof search.candidates)[number]) => {
    if (!c.held_out.length) return "not run";
    if (c.held_out.some((h) => !h.publishable)) return "had execution errors";
    if (!c.confirmed) return "no";
    return search.decision === "abstain" ? "yes, but the record abstains" : "yes (recorded)";
  };
  const runs = search.candidates.flatMap((c) => c.held_out.map((h) => ({ c, h })));
  const best = search.candidates.find((c) => c.id === search.recommended);
  // These tables are wider than the column, so the keyboard must be able to scroll them.
  const wide = (label: string, element: HTMLElement) => {
    element.tabIndex = 0;
    element.setAttribute("role", "region");
    element.setAttribute("aria-label", label);
    return element;
  };
  // A recommendation can stand with some losses; say so next to it, not only in a table.
  const most = (pick: (h: (typeof runs)[number]["h"]) => number) => Math.max(0, ...(best?.held_out ?? []).map(pick));
  const lost = most((h) => h.lost);
  const maybe = most((h) => h.possibly_lost);
  const group = most((h) => -h.worst_group_lower);
  const found = (stage: string, fail: number, unsure: number, worst: number) => {
    const parts = [
      fail > 0 && `${share(fail)} of trials went from pass to fail`,
      unsure > 0 && `${share(unsure)} went from pass to unknown or error`,
      worst > 0 && `the worst group could be down by ${share(worst)}`,
    ].filter(Boolean);
    return parts.length ? `${stage}: ${parts.join("; ")}.` : "";
  };
  const losses = best ? [
    found("At the search stage", best.lost, best.possibly_lost, 0),
    found("In held-out runs, at most", lost, maybe, group),
  ].filter(Boolean).join(" ") : "";
  fill("search-body",
    h("p", { className: "banner", role: "note" },
      "FROM A SEPARATE FILE · The studio did not run this search, cannot confirm it and cannot tell whether it belongs to the run shown. Nothing has been applied."),
    h("p", { id: "search-decision" }, search.decision === "recommend"
      ? `The record says: recommend ${edited(best!.edits)}. The studio has not confirmed it.`
      : search.decision === "tradeoffs" ? "The record says: trade-offs, no single edit is recommended."
        : "The record says: abstain, no edit is recommended."),
    losses ? h("p", { id: "search-losses", className: "banner" }, losses) : null,
    h("h3", {}, "Reasons given in the file"),
    search.reasons.length ? h("ul", {}, search.reasons.map((r) => h("li", {}, r))) : h("p", {}, "None."),
    wide("Candidates", table("Candidates as recorded. Changes are against the unedited design, as a share of paired trials, at the search stage.",
      ["Edit", "Within declared bounds", "Passed the record's held-out checks", "Constraints", "Change, lower to upper",
        "Pass became fail", "Pass became unknown or error", "Verdict", "On the front"],
      search.candidates.map((c) => [edited(c.edits), c.within_space ? "yes" : "no, outside", heldOut(c), limits(c),
        `${signed(c.change_lower)} to ${signed(c.change_upper)}`, share(c.lost), share(c.possibly_lost),
        words(c.verdict), c.on_front ? "yes" : "no"]), { id: "search-table" })),
    runs.length ? wide("Held-out runs", table("Every held-out run in the record",
      ["Edit", "Run", "Change, lower bound", "Pass became fail", "Pass became unknown or error", "Verdict", "Worst group", "Execution errors"],
      runs.map(({ c, h: held }) => [edited(c.edits), words(held.run), signed(held.change_lower), share(held.lost),
        share(held.possibly_lost), words(held.verdict), `${held.worst_group}: ${signed(held.worst_group_lower)}`,
        held.publishable ? "none" : "yes"]), { id: "held-out-table" })) : null,
    search.rejected.length ? wide("Rejected edits", table("Edits rejected before simulation", ["Edit", "Constraints"],
      search.rejected.map((c) => [edited(c.edits), limits(c)]), { id: "rejected-table" })) : null,
    h("p", { id: "search-coverage" }, [
      search.exhaustive ? "The record says every combination in the declared grid was considered." : "The record says the search did not cover everything.",
      search.screen_valid ? "" : " The record says its screening bound was contradicted.",
      search.screened_out.length ? ` ${search.screened_out.length} edits were screened out by a bound without a full evaluation.` : "",
      search.unsearched.length ? ` Not searched: ${search.unsearched.join(", ")}.` : "",
    ].join("")),
    h("p", { className: "muted" }, `Recorded scope: ${search.scope}`));
}

function render(): void {
  stop(); // a re-render replaces the slider and may change what is selected
  const key = (document.activeElement as HTMLElement | null)?.dataset?.key;
  renderHeader();
  renderSelectors();
  renderViewControls();
  renderTimeline();
  renderInspector();
  renderCompare();
  renderAuthoring();
  renderExports();
  renderFrame();
  if (key) document.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`)?.focus();
}

renderSearch();
render();
document.body.dataset.ready = "true";
if (!offline && state.draft) {
  fetch("/capabilities").then((r) => r.json()).then((c) => set({ canRun: Boolean(c.run) })).catch(() => {});
}
