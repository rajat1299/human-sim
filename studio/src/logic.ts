// View logic over stored results. Nothing here decides whether a person can do
// something; it formats, tabulates and compares what the bundle already says.
import type { Bundle, Check, Experiment, Trial } from "./bundle";

export type Status = Check["status"];
export type Shown = Status | "missing" | "stale";
export const STATUSES: Status[] = ["pass", "fail", "unknown", "error"];

export const BADGE: Record<Shown, { symbol: string; word: string; meaning: string }> = {
  pass: { symbol: "✓", word: "pass", meaning: "a witness exists under the displayed checks" },
  fail: { symbol: "✕", word: "fail", meaning: "proved failure under the stated assumptions" },
  unknown: { symbol: "?", word: "unknown", meaning: "unresolved; this is not a proof of failure" },
  error: { symbol: "!", word: "error", meaning: "invalid input or execution error" },
  missing: { symbol: "–", word: "not assessed", meaning: "no stored result" },
  stale: { symbol: "↻", word: "stale", meaning: "the draft changed after this result was computed" },
};

export const REASONS: Record<string, string> = {
  outside_outer_bound: "the target is farther than the straight arm, so no pose can reach it",
  inside_inner_bound: "the target is closer than the folded arm can place the wrist",
  fixed_root_outside_goal: "the actor may not move and the goal is out of reach",
  no_verified_branch: "neither elbow position passed every check; that is not a proof that none can",
  unsupported_direction: "the diagnostic cannot search this direction",
  clearance: "a link is closer to an obstacle than allowed",
  flexion_limit: "the elbow angle is outside the allowed range",
  invalid_link_geometry: "the pose does not fit the arm",
  no_verified_route: "none of the routes tried was verified; other routes were not ruled out, so this is not a failure",
  budget_exhausted: "the search stopped at its budget, so this is not a failure",
  registry_unavailable: "scene, device and capability data are missing, so nothing was run",
};

/** The studio's one number formatter. Without places the number is exact; with them, a
 *  nonzero value is still never shown as zero. */
export function formatNumber(value: number, places?: number): string {
  if (places === undefined) return String(value);
  return value !== 0 && Number(value.toFixed(places)) === 0 ? String(Number(value.toPrecision(2))) : value.toFixed(places);
}

/** Control, direction and zero-width characters written out, so they cannot reorder or hide text. */
export function visible(text: string): string {
  return text.replace(/(?!\n)[\p{Cc}\p{Cf}]/gu, (c) => `\\u{${c.codePointAt(0)!.toString(16)}}`);
}

/** A record's string. Quoted when it would otherwise read as a number, null or nothing. */
export function shownText(text: string): string {
  let other = text === "" || text !== text.trim();
  try { JSON.parse(text); other = true; } catch { /* ordinary words */ }
  return visible(other ? JSON.stringify(text) : text);
}

export function formatValue(value: number | null | undefined, unit: string | null | undefined): string {
  if (value === null || value === undefined) return "—";
  if (unit === "m") return `${formatNumber(value * 1000, 2)} mm`;
  if (unit === "deg") return `${formatNumber(value, 2)}°`;
  return `${Number(value.toPrecision(6))}${unit ? ` ${unit}` : ""}`;
}

/** Worst stored status among a trial's checks for one predicate, or its stored outcome. */
export function statusFor(trial: Trial | undefined, measure: string): Status | "missing" {
  if (!trial) return "missing";
  if (measure === "outcome") return trial.status ?? "missing";
  const found = trial.checks.filter((c) => c.predicate === measure).map((c) => c.status);
  return (["error", "fail", "unknown", "pass"] as const).find((s) => found.includes(s)) ?? "missing";
}

const index = new WeakMap<Bundle, Map<string, Trial>>();
export function findTrial(bundle: Bundle, design: string, body: string, policy: string): Trial | undefined {
  let trials = index.get(bundle);
  if (!trials) index.set(bundle, trials = new Map(bundle.trials.map((t) => [JSON.stringify([t.design, t.body, t.policy]), t])));
  return trials.get(JSON.stringify([design, body, policy]));
}

export function measuresOf(bundle: Bundle): string[] {
  const predicates = new Set(bundle.trials.flatMap((t) => t.checks.map((c) => c.predicate)));
  return [...(bundle.trials.some((t) => t.status) ? ["outcome"] : []), ...predicates];
}

/** Designs whose shown results no longer match what the draft describes. */
export function staleDesigns(bundle: Bundle, draft: Experiment | null, overrides: number): Set<string> {
  const all = new Set(bundle.designs.map((d) => d.id));
  if (overrides > 0) return all;
  const stored = bundle.experiment;
  if (!stored || !draft) return new Set();
  // Other settings only matter if this experiment is what produced the results.
  const withoutDesigns = (e: Experiment) => canonical({ ...e, designs: [] });
  if (bundle.run.experiment_ran && withoutDesigns(stored) !== withoutDesigns(draft)) return all;
  const stale = new Set<string>();
  for (const shown of bundle.designs) {
    const drafted = draft.designs.find((d) => d.id === shown.id);
    const known = stored.designs.some((d) => d.id === shown.id);
    // A design the experiment never had (an extra obstacle, say) cannot be described by
    // edits, so a draft that uses its name is a different design.
    if (drafted ? !known || !sameEdits(drafted.edits_m, shown.edits_m) : known) stale.add(shown.id);
  }
  // Every other design is a delta from the one with no edits, so editing that moves all of them.
  return bundle.designs.some((d) => d.edits_m.length === 0 && stale.has(d.id)) ? all : stale;
}

function sameEdits(a: [string, number | string][], b: [string, number | string][]): boolean {
  const other = new Map(b);
  return a.length === b.length && a.every(([name, value]) => {
    const prior = other.get(name);
    return typeof value === "number" && typeof prior === "number"
      ? Math.abs(prior - value) < 1e-9 : prior === value;
  });
}

/** Designs in the draft that have no stored results. */
export function unrunDesigns(bundle: Bundle, draft: Experiment | null): string[] {
  const shown = new Set(bundle.designs.map((d) => d.id));
  return (draft?.designs ?? []).map((d) => d.id).filter((id) => !shown.has(id));
}

/** Why a draft cannot be used by the editor, or null. The contract is checked by the server. */
export function unusable(draft: unknown): string | null {
  const object = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
  const text = (v: unknown) => typeof v === "string" && v !== "";
  const edit = (v: unknown) => Array.isArray(v) && v.length === 2 && text(v[0]) && (Number.isFinite(v[1]) || text(v[1]));
  if (!object(draft)) return "an experiment is a JSON object";
  if (!Array.isArray(draft.designs) || !draft.designs.every((d) => object(d) && text(d.id) && Array.isArray(d.edits_m) && d.edits_m.every(edit))) {
    return "designs must each have an id and edits_m pairs of variable and metres or a choice";
  }
  const unique = (names: string[]) => new Set(names).size === names.length;
  const designs = draft.designs as { id: string; edits_m: [string, number | string][] }[];
  if (!unique(designs.map((d) => d.id)) || !designs.every((d) => unique(d.edits_m.map((e) => e[0])))) {
    return "design ids, and the variables one design edits, must not repeat";
  }
  if (!Array.isArray(draft.actions) || !draft.actions.every((a) => object(a) && text(a.id) && text(a.op) && text(a.target) && (a.after === undefined || Array.isArray(a.after)))) {
    return "actions need an id, op and target, with an optional after list";
  }
  if (!object(draft.search) || !Array.isArray(draft.search.variables)) return "search.variables is missing";
  if (!object(draft.population) || !Number.isFinite(draft.population.identities)) return "population.identities is missing";
  return Number.isFinite(draft.seed) ? null : "seed is missing";
}

function canonical(value: unknown): string {
  return JSON.stringify(value, (_key, v) =>
    v && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => a.localeCompare(b)))
      : v);
}

export interface Change { predicate: string; from: Status | "missing"; to: Status | "missing"; at: number | null }

/** True only when stored times show one change before all the others. */
export function ordered(changes: Change[]): boolean {
  return changes.length > 1 && changes.every((c) => c.at !== null) && changes[0].at! < changes[1].at!;
}

/** Predicates whose stored status differs, earliest stored interval first. */
export function changedChecks(base: Trial | undefined, candidate: Trial | undefined): Change[] {
  const predicates = new Set([...(base?.checks ?? []), ...(candidate?.checks ?? [])].map((c) => c.predicate));
  return [...predicates]
    .map((predicate) => {
      const starts = [...(base?.checks ?? []), ...(candidate?.checks ?? [])]
        .filter((c) => c.predicate === predicate && c.status !== "pass" && c.interval).map((c) => c.interval![0]);
      return {
        predicate, from: statusFor(base, predicate), to: statusFor(candidate, predicate),
        at: starts.length ? Math.min(...starts) : null,
      };
    })
    // A check that exists on one side only (a posture angle without a witness) is not a change.
    .filter((c) => c.from !== c.to && c.from !== "missing" && c.to !== "missing")
    .sort((a, b) => (a.at ?? Infinity) - (b.at ?? Infinity));
}

export interface Pairing { validity: Trial["validity"]; body: string; from: Status | "missing"; to: Status | "missing" }

/** True unless every body's two trials carry the same pairing key, so were the same draw. */
export function unpaired(bundle: Bundle, baseline: string, candidate: string, policy: string): boolean {
  return bundle.bodies.some((b) => {
    const x = findTrial(bundle, baseline, b.id, policy)?.pair;
    const y = findTrial(bundle, candidate, b.id, policy)?.pair;
    const both = findTrial(bundle, baseline, b.id, policy) && findTrial(bundle, candidate, b.id, policy);
    return Boolean(both) && (!x || !y || x !== y);
  });
}

/** One row per body. A pair is validated only when both sides are. */
export function pairings(
  bundle: Bundle, baseline: string, candidate: string, policy: string, measure: string,
  bodies: string[],
): Pairing[] {
  return bodies.map((body) => {
    const a = findTrial(bundle, baseline, body, policy);
    const b = findTrial(bundle, candidate, body, policy);
    return {
      body,
      validity: a?.validity === "validated" && b?.validity === "validated" ? "validated" : "provisional",
      from: statusFor(a, measure),
      to: statusFor(b, measure),
    };
  });
}

/** The label of a simulated study, only when the run shown says it is that study. */
export function simulatedRun(bundle: Bundle): string | undefined {
  const label = (bundle.search?.simulated as { label?: string } | null | undefined)?.label;
  return label && bundle.run.fixture_label?.startsWith(label) ? label : undefined;
}

/** True when a simulated study's search record is its own: the comparisons shown were copied from
 * it. A record loaded with --design does not match them. */
export function ownSearch(bundle: Bundle): boolean {
  const candidates = (bundle.search?.candidates ?? []) as { comparison?: unknown }[];
  const records = (bundle.comparisons ?? []).flatMap((c) => (c.record ? [JSON.stringify(c.record)] : []));
  return Boolean(simulatedRun(bundle)) && records.length > 0
    && records.every((r) => candidates.some((c) => JSON.stringify(c.comparison) === r));
}

/** Stored violations with a time, soonest first. */
export function violations(checks: Check[]): Check[] {
  return checks
    .filter((c) => c.status === "fail" && c.interval)
    .sort((a, b) => a.interval![0] - b.interval![0]);
}

export function nearestIndex(times: number[], t: number): number {
  return times.reduce((best, time, i) => (Math.abs(time - t) < Math.abs(times[best] - t) ? i : best), 0);
}
