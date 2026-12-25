// The words and counts of the plain-English page. Everything here is read from the bundle;
// nothing decides whether a person can do something.
import type { Bundle, Trial } from "./bundle";
import { findTrial, formatNumber, ownSearch, simulatedRun, visible } from "./logic";

type Edits = [string, number | string][];
type Design = Bundle["designs"][number];

export type State = "managed" | "unsure" | "reach" | "none";
export const STATES: State[] = ["managed", "unsure", "reach", "none"];
export const STATE_KEY: Record<State, string> = {
  managed: "Managed it",
  unsure: "Not sure: the computer couldn’t work it out",
  reach: "Can’t reach: the cup is too far for their arm",
  none: "No result",
};
export const STATE_SHORT: Record<State, string> = {
  managed: "managed it", unsure: "not sure", reach: "can’t reach", none: "no result",
};

export function stateOf(trial: Trial | undefined): State {
  return trial?.status === "pass" ? "managed" : trial?.status === "unknown" ? "unsure"
    : trial?.status === "fail" ? "reach" : "none";
}

const ARM_TORSO = "arm_against_torso_not_modelled";
const ACTIONS = ["approach handle", "grasp_and_remove cup", "open door"];

const candidates = (bundle: Bundle) => (bundle.search?.candidates ?? []) as { id: string; edits: Edits }[];
const verdict = (bundle: Bundle) => bundle.search?.simulated as
  { label?: string; recommended?: string | null; reasons?: string[]; not_assessed?: string[]; assumptions?: string[] };
const policyOf = (bundle: Bundle) => [...new Set([...bundle.trials.map((t) => t.policy), ...(bundle.policies ?? [])])];

/** Whether these words are true of this run: the simulated take-a-cup study and nothing else. */
export function qualifies(bundle: Bundle): boolean {
  if (!simulatedRun(bundle) || !ownSearch(bundle) || policyOf(bundle).length !== 1) return false;
  const actions = (bundle.experiment?.actions ?? []).map((a) => `${a.op} ${a.target}`).sort();
  return bundle.run.experiment_ran === true && actions.join() === ACTIONS.join()
    && bundle.designs.some((d) => d.edits_m.length === 0)
    // the story slides the shelf and the cup, so those are the only changes it can tell
    && bundle.designs.every((d) => d.edits_m.every(([variable, value]) => Object.hasOwn(EDITS, variable) && typeof value === "number"))
    && bundle.bodies.length > 0 && bundle.bodies.every((b) => typeof b.measurements_m?.stature === "number")
    && sameVerdict(bundle);
}

const editsKey = (edits: Edits) => JSON.stringify([...edits].sort());

/** The stored kitchen the search recommends, if it recommends one. */
export function recommendedDesign(bundle: Bundle): Design | undefined {
  const found = candidates(bundle).find((c) => c.id === verdict(bundle).recommended);
  return found && bundle.designs.find((d) => editsKey(d.edits_m as Edits) === editsKey(found.edits));
}

/** Whether the comparisons, copied from the run, say what the search record says. A record loaded
 *  with --design need not, and its verdict is then not the study's own. The wording is
 *  reports/simulated.py's. */
function sameVerdict(bundle: Bundle): boolean {
  const { label, recommended, reasons = [], not_assessed = [] } = verdict(bundle);
  const best = recommendedDesign(bundle);
  const rows = bundle.comparisons ?? [];
  if (recommended && (!best || !rows.length)) return false;
  const noted = reasons.length ? `${recommended ? ". Noted: " : ": "}${reasons.join("; ")}` : "";
  const skipped = not_assessed.map((name) => name.replaceAll("_", " ")).join(", ");
  return rows.every((row) => {
    const said = !best ? "no recommendation" : row.candidate === best.id ? `the simulation recommends ${best.id}`
      : `the simulation recommends ${best.id}, not this design`;
    return Boolean(row.recommendation?.startsWith(`${label}: ${said}${noted}. Not assessed: ${skipped}.`));
  });
}

const centimetres = (metres: number) => Number(formatNumber(Math.round(Math.abs(metres) * 1e6) / 1e4, 1));

const EDITS: Record<string, [string, string, string]> = {
  "shelf.top_y": ["shelf", "higher", "lower"],
  "cup.rest_z": ["cup", "further forward", "further back"],
};

export function plainName(edits: Edits): string {
  if (!edits.length) return "Today’s kitchen";
  const said = [...edits]
    .sort(([a], [b]) => Number(b === "shelf.top_y") - Number(a === "shelf.top_y"))
    .map(([variable, value]) => {
      const [thing, more, less] = EDITS[variable]; // qualifies() lets no other change through
      return `${thing} ${centimetres(value as number)} cm ${(value as number) > 0 ? more : less}`;
    })
    .join(", ");
  return said.charAt(0).toUpperCase() + said.slice(1);
}

export const today = (bundle: Bundle): Design => bundle.designs.find((d) => d.edits_m.length === 0)!;
export const trialOf = (bundle: Bundle, design: string, body: string) =>
  findTrial(bundle, design, body, policyOf(bundle)[0] ?? "");

export function counts(bundle: Bundle, design: string): Record<State, number> {
  const out = { managed: 0, unsure: 0, reach: 0, none: 0 };
  for (const body of bundle.bodies) out[stateOf(trialOf(bundle, design, body.id))]++;
  return out;
}

/** A fail is only "can't reach" where the outer reach check is what failed. */
const outOfReach = (trial: Trial | undefined) =>
  Boolean(trial?.checks.some((c) => c.predicate === "outer_reach" && c.status === "fail"));

/** The short words for a state, over one person or over everyone in a kitchen. */
export function stateShort(bundle: Bundle, state: State, design: string, body?: string): string {
  if (state !== "reach") return STATE_SHORT[state];
  const all = (body ? [body] : bundle.bodies.map((b) => b.id)).map((id) => trialOf(bundle, design, id));
  return all.every((t) => stateOf(t) !== "reach" || outOfReach(t)) ? STATE_SHORT.reach : "can’t do it";
}

export const stateKey = (bundle: Bundle, state: State): string =>
  state === "reach" && bundle.designs.some((d) => stateShort(bundle, state, d.id) !== STATE_SHORT.reach)
    ? "Can’t do it" : STATE_KEY[state];

export const noResults = (bundle: Bundle, design: string) => counts(bundle, design).none === bundle.bodies.length;

export const managedCount = (bundle: Bundle, design: string) => noResults(bundle, design)
  ? "No results stored" : `${counts(bundle, design).managed} of ${bundle.bodies.length} managed it`;

/** The warning for a file that does not hold every result, or nothing. */
export const incomplete = (bundle: Bundle): string =>
  !bundle.run.complete || bundle.designs.some((d) => counts(bundle, d.id).none)
    ? "Some results are missing from this file, so the counts are not complete." : "";

export function headline(bundle: Bundle): string {
  const id = verdict(bundle).recommended;
  const found = candidates(bundle).find((c) => c.id === id);
  return found ? `The simulation suggests: ${plainName(found.edits)}` : "We can’t say yet which kitchen works best";
}

/** "the shelf 20 cm lower and the cup 10 cm further forward", for use inside a sentence. */
export function withWhat(edits: Edits): string {
  const name = plainName(edits);
  return `the ${name.charAt(0).toLowerCase()}${name.slice(1)}`.replace(", cup ", " and the cup ");
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export function lead(bundle: Bundle): string {
  const bodies = bundle.bodies.length, changed = bundle.designs.length - 1;
  const where = changed ? `in today’s kitchen and in ${plural(changed, "changed version")}` : "in today’s kitchen";
  const all = bundle.designs.map((d) => counts(bundle, d.id));
  const unsure = all.reduce((sum, c) => sum + c.unsure, 0), none = all.reduce((sum, c) => sum + c.none, 0);
  const tries = bodies * bundle.designs.length;
  const first = `${plural(bodies, "virtual adult")} ${none ? "were each meant to try" : "each tried"} to open the wall cabinet and take out a cup, ${where}.`;
  const second = unsure === 0 ? ""
    : all.every((c) => c.unsure * 2 > bodies) ? " For most of them, the computer could not work out whether they could do it."
    : ` In ${unsure} of ${tries} tries, the computer could not work out whether the person could do it.`;
  return first + second + (none ? ` ${none} of ${tries} tries have no result.` : "");
}

export type Stuck = "approach" | "open" | "take" | "rest" | "unrecorded";
export const STUCK_STEPS: ["approach" | "open" | "take", string, string][] = [
  ["approach", "Walking up to the cabinet", "couldn’t find a way to walk up to the cabinet"],
  ["open", "Opening the door", "couldn’t find a way to open the door"],
  ["take", "Taking out the cup", "couldn’t find a way to take out the cup"],
];

/** What the computer did, for one place it can stop. */
export const stuckSaid = (at: Stuck): string => STUCK_STEPS.find(([step]) => step === at)?.[2]
  ?? (at === "rest" ? "found all three steps, but the movement did not meet every check" : "did not record how far it got");

/** The first of the three steps the stored checks do not show as done. */
export function stuckAt(trial: Trial): Stuck {
  for (const [step] of STUCK_STEPS) {
    const check = trial.checks.find((c) => c.predicate === `step:${step}`);
    if (!check) return "unrecorded";
    if (check.status !== "pass") return step;
  }
  return "rest";
}

export const personName = (bundle: Bundle, body: string): string =>
  `Person ${bundle.bodies.findIndex((b) => b.id === body) + 1}`;
export const stature = (bundle: Bundle, body: string): number =>
  bundle.bodies.find((b) => b.id === body)!.measurements_m!.stature;

export function caption(bundle: Bundle, design: string, body: string): string {
  const who = `${personName(bundle, body)}, ${stature(bundle, body).toFixed(2)} m tall`;
  const trial = trialOf(bundle, design, body);
  const state = stateOf(trial);
  if (state === "managed") return `${who}, managed it in this kitchen.`;
  if (state === "reach") {
    return outOfReach(trial)
      ? `${who}: can’t reach. Even at full stretch, the cup is too far away for this person’s arm.`
      : `${who}: the computer showed this person can’t do it in this kitchen.`;
  }
  if (state === "none") {
    return `${who}: no result. ${trial?.status === "error" ? "The computer hit an error." : "Nothing is stored for this person in this kitchen."}`;
  }
  const at = stuckAt(trial!);
  let why = `The computer ${stuckSaid(at)}.`;
  if ((trial!.unresolved ?? []).includes(ARM_TORSO)) {
    // where every step was found, this is what was left to say
    const arm = "simple body shape can’t tell this person’s arm from their torso, so it could never say yes.";
    why = at === "rest" ? `The computer’s ${arm}` : `${why} Its ${arm}`;
  }
  return `${who}: not sure. ${why} That does not mean they can’t.`;
}

/** Who waits where in the crowd: for each place, row by row and `across` to a row, the index of
 *  the body that stands there. Illustration, kept through the whole story. Whoever can't reach
 *  stands in the middle of the front row, then those who manage it only with the story's change.
 *  In the places left, row by row, those not sure are spread evenly among everyone else, so that
 *  they bunch neither in front nor at the back. `actor` walks out of the crowd, so is always in the front row. */
export function crowdSeats(bundle: Bundle, actor: number, across: number): number[] {
  const kitchens = [today(bundle).id, bestDesign(bundle).id];
  const some = (i: number, state: State) => kitchens.some((d) => stateOf(trialOf(bundle, d, bundle.bodies[i].id)) === state);
  const all = bundle.bodies.map((_, i) => i);
  const { gained } = changeFromToday(bundle);
  const reach = all.filter((i) => some(i, "reach"));
  const first = [...reach, ...all.filter((i) => gained.includes(bundle.bodies[i].id) && !reach.includes(i))];
  if (!first.slice(0, across).includes(actor)) {
    if (first.includes(actor)) first.splice(first.indexOf(actor), 1);
    first.splice(Math.min(reach.length, across - 1), 0, actor);
  }
  const rest = all.filter((i) => !first.includes(i));
  const open = rest.filter((i) => some(i, "unsure")), others = rest.filter((i) => !open.includes(i));
  // each of the two lists is laid evenly over the whole length, and the two are merged
  const mix = [open, others].flatMap((list) => list.map((body, k) => ({ body, at: (k + 0.5) / list.length })))
    .sort((a, b) => a.at - b.at).map((p) => p.body);
  // the places of each row from its middle outwards
  const middleOut = all.map((slot) => {
    const row = Math.floor(slot / across), count = Math.min(across, all.length - row * across);
    return { slot, row, off: Math.abs((slot % across) - (count - 1) / 2) };
  }).sort((a, b) => a.row - b.row || a.off - b.off);
  const seats: number[] = new Array(all.length);
  first.forEach((body, k) => { seats[middleOut[k].slot] = body; });
  for (const slot of all) seats[slot] ??= mix.shift()!;
  return seats;
}

/** Someone who managed it today, if anyone did, in as many kitchens as possible; ties go to
 *  the first listed. */
export function defaultBody(bundle: Bundle): string {
  const managed = (design: string, body: string) => stateOf(trialOf(bundle, design, body)) === "managed";
  const now = today(bundle).id;
  const rank = (body: string) =>
    (managed(now, body) ? bundle.designs.length : 0) + bundle.designs.filter((d) => managed(d.id, body)).length;
  return bundle.bodies.reduce((best, b) => (rank(b.id) > rank(best) ? b.id : best), bundle.bodies[0].id);
}

export function shortestManaged(bundle: Bundle): string {
  const tall = bundle.bodies
    .filter((b) => bundle.designs.some((d) => stateOf(trialOf(bundle, d.id, b.id)) === "managed"))
    .map((b) => b.measurements_m!.stature);
  return tall.length ? `The shortest person who managed it in any kitchen is ${Math.min(...tall).toFixed(2)} m tall.` : "";
}

/** "31 are not sure and 1 has no result", as far as either is true. */
function open({ unsure, none }: Record<State, number>): string {
  return [unsure > 0 && `${unsure} ${unsure === 1 ? "is" : "are"} not sure`,
    none > 0 && `${none} ${none === 1 ? "has" : "have"} no result`].filter(Boolean).join(" and ");
}

const changedKitchens = (bundle: Bundle) => bundle.designs.filter((d) => d !== today(bundle));

/** The changed kitchen with the most people the computer gave no answer for. */
function leastSettled(bundle: Bundle): { where: string; counts: Record<State, number> } {
  const all = changedKitchens(bundle).map((d) => counts(bundle, d.id));
  const most = all.reduce((a, b) => (b.unsure + b.none > a.unsure + a.none ? b : a));
  return { where: all.length === 1 ? "in the changed kitchen" : "in one changed kitchen", counts: most };
}

const NO_TODAY = "No results are stored for today’s kitchen";
const NO_CHANGED = "No results are stored for any changed kitchen";
const noChangedResults = (bundle: Bundle) =>
  bundle.designs.length > 1 && changedKitchens(bundle).every((d) => noResults(bundle, d.id));

/** Why more people managing it proves nothing, where none of those a changed kitchen adds was
 *  shown unable to do it today. Nothing where that is not so of every kitchen given. */
function unproven(bundle: Bundle, kitchens: Design[]): string | undefined {
  const base = today(bundle).id;
  const is = (design: string, body: string) => stateOf(trialOf(bundle, design, body));
  const all = kitchens.map((k) => {
    const gained = bundle.bodies.filter((b) => is(k.id, b.id) === "managed" && is(base, b.id) !== "managed");
    return {
      gained: gained.map((b) => b.id), proven: gained.some((b) => is(base, b.id) !== "unsure"),
      lost: bundle.bodies.some((b) => is(base, b.id) === "managed" && is(k.id, b.id) !== "managed"),
    };
  });
  if (all.some((k) => !k.gained.length || k.proven)) return undefined;
  // a number only where every kitchen adds the very same people
  const same = new Set(all.map((k) => k.gained.join())).size === 1;
  const n = all[0].gained.length, one = same && n === 1;
  const change = kitchens.length === 1 ? "the" : "a";
  const only = `who managed it only with ${change} change`;
  const who = all.some((k) => k.lost)
    ? (same ? `${plural(n, "person", "people")} ${only}` : `people in each ${only}`)
    : (same ? `${n} extra ${n === 1 ? "person" : "people"}` : "extra people in each");
  return `The ${who} ${one ? "was" : "were"} “not sure” in today’s kitchen, not proven unable. So we can’t say ${
    change} change is what helped them.`;
}

/** What the counts suggest, and why that is not an answer. */
export function hint(bundle: Bundle): string[] {
  const rows = bundle.designs.map((d) => ({ design: d, ...counts(bundle, d.id) }));
  const now = rows.find((r) => r.design === today(bundle))!;
  const max = Math.max(...rows.map((r) => r.managed));
  if (noResults(bundle, now.design.id)) return [`${NO_TODAY}, so nothing can be compared with it.`];
  if (!max) {
    return [`The computer did not find anyone who managed it in ${rows.some((r) => r.none) ? "the results stored" : "any kitchen"}.`];
  }
  const top = rows.filter((r) => r.managed === max);
  const people = (n: number) => plural(n, "person", "people");
  const suggested = rows.find((r) => r.design === recommendedDesign(bundle));
  const out: string[] = [];
  if (suggested && noResults(bundle, suggested.design.id)) {
    out.push(`The simulation suggests ${withWhat(suggested.design.edits_m)}, but no results are stored for that kitchen, so it cannot be compared with today’s.`);
  } else if (suggested) {
    out.push(`The simulation suggests ${withWhat(suggested.design.edits_m)}: ${people(suggested.managed)} managed it there. Today’s kitchen has ${now.managed}.`);
    const higher = higherCount(bundle);
    if (higher) out.push(higher);
    if (open(suggested)) out.push(`But ${open(suggested)} with the suggested change.`);
  } else if (rows.length === 1) {
    out.push(`${people(max)} managed it.`);
  } else if (noChangedResults(bundle)) {
    out.push(`${NO_CHANGED}, so no change can be compared with today’s.`);
  } else if (now.managed === max) {
    const tied = top.filter((r) => r !== now);
    out.push(!tied.length ? `No change did better than today’s kitchen, where ${people(max)} managed it.`
      : tied.length === 1 ? `With ${withWhat(tied[0].design.edits_m)} the count was the same as today’s: ${people(max)} managed it in each.`
      : `${tied.length} changed kitchens tie with today’s: ${people(max)} managed it in each.`);
    const rest = leastSettled(bundle);
    if (open(rest.counts)) out.push(`But ${rest.where}, ${open(rest.counts)}, so a change could still turn out better.`);
  } else {
    out.push(top.length === 1
      ? `The highest count is ${max}, with ${withWhat(top[0].design.edits_m)}. Today’s kitchen has ${now.managed}.`
      : `${top.length} changed kitchens tie for the highest count: ${people(max)} managed it in each. Today’s kitchen has ${now.managed}.`);
    const nothing = !verdict(bundle).recommended && unproven(bundle, top.map((r) => r.design));
    if (nothing) out.push(nothing);
    const most = top.reduce((a, b) => (b.unsure + b.none > a.unsure + a.none ? b : a));
    if (open(most)) out.push(`But ${open(most)} ${top.length === 1 ? "there" : "in one of them"}, so the real order could be different.`);
  }
  out.push(`These are not success rates. “${max} of ${bundle.bodies.length}” does not mean ${max} in ${bundle.bodies.length} people could do it.`);
  return out;
}

/** Said apart from a recommendation: a kitchen where more people managed it than in the one
 *  suggested. */
export function higherCount(bundle: Bundle): string {
  const suggested = recommendedDesign(bundle);
  if (!suggested || noResults(bundle, suggested.id)) return "";
  const best = mostManaged(bundle);
  const max = counts(bundle, best[0].id).managed;
  if (max <= counts(bundle, suggested.id).managed) return "";
  const where = best.length === 1 ? `Another kitchen had a higher count: ${max}, ${inKitchen(best[0])}.`
    : `${best.length} other kitchens had a higher count: ${max} each.`;
  return `${where} ${best.length === 1 ? "It is not the one" : "They are not the one"} suggested.`;
}

const UNCHECKED: Record<string, string> = {
  visibility: "Whether they can see the cup",
  balance_and_gait: "Whether they would lose their balance",
  dynamics: "The forces involved in moving",
  cost: "What the change would cost",
  "constraint:within_budget": "Whether the change fits a budget",
  "constraint:missing_facts": "Whether details missing from the kitchen plan would matter",
  "constraint:valid_assembly": "Whether the changed kitchen fits together properly",
  "constraint:support_contacts": "Whether everything would still be held up properly",
  "constraint:fixed_structure": "Whether walls or other fixed parts would have to move",
  "constraint:preserve_storage": "Whether you keep as much storage space",
  "constraint:clear_opening": "Whether there is still enough clear space to get through",
};

export const unchecked = (bundle: Bundle): string[] =>
  (verdict(bundle).not_assessed ?? []).map((name) => UNCHECKED[name] ?? visible(name));

/** The inputs a reader should know were assumed, from the assumptions the study lists. */
export function guesses(bundle: Bundle): string[] {
  const listed = verdict(bundle).assumptions ?? [];
  const value = (name: string) =>
    listed.find((a) => a.startsWith(`assumption:${name}=`))?.slice(`assumption:${name}=`.length);
  const out: string[] = [];
  const mass = value("cup.mass_kg"), grip = value("cup.friction");
  const cup = [mass !== undefined && `how heavy the cup is (${visible(mass)} kg)`,
    grip !== undefined && "how well fingers grip it"].filter(Boolean).join(" and ");
  if (cup) out.push(`We guessed ${cup}.`);
  if (listed.some((a) => a.startsWith("published:"))) {
    const profile = value("profile")?.match(/^(female|male):(\d+)/);
    const who = profile ? ` (a ${profile[1] === "female" ? "woman" : "man"} aged ${profile[2]})` : "";
    out.push(`Grip strength and how far joints bend come from published figures for one kind of person${who}, used for everyone.`);
  }
  if (listed.some((a) => a.startsWith("assumption:authored_joint_limits="))) {
    out.push("Some limits on how joints move were set by hand.");
  }
  return out;
}

// --- The story ---

export const storyTitle = (bundle: Bundle) => `Can ${bundle.bodies.length} people reach this cup?`;

export const shortAnswer = (bundle: Bundle) => verdict(bundle).recommended
  ? "The short answer: the simulation suggests one change." : "The short answer: we can’t say yet.";

export const verdictTitle = (bundle: Bundle) => `${headline(bundle)}.`;

/** The kitchens with the most people who managed it, first listed first. */
export function mostManaged(bundle: Bundle): Design[] {
  const max = Math.max(...bundle.designs.map((d) => counts(bundle, d.id).managed));
  return bundle.designs.filter((d) => counts(bundle, d.id).managed === max);
}

/** The kitchen the story turns to after today's: the recommended one, else the one with the
 *  highest count, or today's itself where no change did better. */
export function bestDesign(bundle: Bundle): Design {
  const best = mostManaged(bundle);
  return recommendedDesign(bundle) ?? (best.includes(today(bundle)) ? today(bundle) : best[0]);
}

export const inKitchen = (design: Design) =>
  design.edits_m.length ? `with ${withWhat(design.edits_m)}` : "in today’s kitchen";

/** The line under the one person's attempt. */
export function attemptEnd(bundle: Bundle, design: string, body: string): string {
  const tall = `${stature(bundle, body).toFixed(2)} m tall.`;
  const found = bundle.designs.find((d) => d.id === design)!;
  if (stateOf(trialOf(bundle, design, body)) === "managed") {
    return `${tall} The computer found a way to do it ${inKitchen(found)}.`;
  }
  return `${tall} ${caption(bundle, design, body).split(/(?<=tall)[,:] /)[1]?.replace(/^./, (c) => c.toUpperCase()) ?? ""}`;
}

/** Today's count beside the count with the change the story turns to. */
export function changeFromToday(bundle: Bundle): { title: string; lines: string[]; gained: string[]; lost: string[] } {
  const base = today(bundle), best = bestDesign(bundle);
  const managed = (design: string) => bundle.bodies.filter((b) => stateOf(trialOf(bundle, design, b.id)) === "managed").map((b) => b.id);
  const before = managed(base.id), after = managed(best.id);
  const gained = after.filter((id) => !before.includes(id));
  // without a result there, nobody can be said to have not managed it
  const lost = before.filter((id) => !after.includes(id) && stateOf(trialOf(bundle, best.id, id)) !== "none");
  const people = (n: number) => plural(n, "person", "people");
  if (bundle.designs.length === 1) return { title: `${people(before.length)} managed it.`, lines: ["No changed kitchen was tried."], gained, lost };
  if (noResults(bundle, base.id)) {
    return { title: `${NO_TODAY}.`, lines: ["So no changed kitchen can be compared with it."], gained: [], lost };
  }
  const change = inKitchen(best).replace(/^with /, "");
  // only a recommendation can turn the story to a kitchen without results
  if (best !== base && noResults(bundle, best.id)) {
    return { title: `${people(before.length)} managed it today.`, gained: [], lost,
      lines: [`The change the simulation suggests: ${change}.`, "No results are stored for that kitchen, so it cannot be compared with today’s."] };
  }
  if (noChangedResults(bundle)) {
    return { title: `${people(before.length)} managed it today.`, lines: [`${NO_CHANGED}, so no change can be compared with today’s.`], gained, lost };
  }
  if (best === base) {
    const tied = mostManaged(bundle).length - 1;
    const stored = bundle.designs.some((d) => counts(bundle, d.id).none) ? ", in the results stored" : "";
    return {
      title: before.length ? "No change did better than today’s kitchen." : `Nobody managed it in any kitchen${stored}.`,
      lines: [...(before.length ? [`${people(before.length)} managed it today. ${!tied ? "No changed kitchen had more."
        : tied === 1 ? "One changed kitchen had the same count." : `${tied} changed kitchens had the same count.`}`] : []),
      stillUnsure(bundle)],
      gained, lost,
    };
  }
  const ties = mostManaged(bundle).length;
  const lines = recommendedDesign(bundle)
    ? [`The change the simulation suggests: ${change}.`, higherCount(bundle)].filter(Boolean)
    : [ties > 1 ? `${ties} changed kitchens tie for the highest count. Shown: ${change}.`
      : `The highest count was ${inKitchen(best)}.`];
  if (lost.length) lines.push(`${people(lost.length)} who managed it today did not manage it there.`);
  const left = open(counts(bundle, best.id));
  if (left) lines.push(`${left.charAt(0).toUpperCase()}${left.slice(1)} with this change.`);
  return { title: `${before.length} managed it today. ${after.length} did with this change.`, lines, gained, lost };
}

/** What is left open after the counts. Where today's kitchen is as high as any, only the changed
 *  kitchens could still turn out better, so it is their gaps that are said. */
export function stillUnsure(bundle: Bundle): string {
  const shown = bestDesign(bundle);
  if (noChangedResults(bundle)) return `${NO_CHANGED}.`;
  if (shown === today(bundle) && bundle.designs.length > 1) {
    const rest = leastSettled(bundle);
    return open(rest.counts) ? `But ${rest.where}, ${open(rest.counts)}.`
      : "Every person got an answer in the changed kitchens.";
  }
  const said = open(counts(bundle, shown.id));
  // the reader needs telling which kitchen this is, with nothing stored for today or where
  // nothing but a tie picked it
  const tied = !recommendedDesign(bundle) && mostManaged(bundle).length > 1;
  const where = shown !== today(bundle) && (tied || noResults(bundle, today(bundle).id)) ? inKitchen(shown) : "";
  if (!said) return where ? `Every person got an answer ${where}.` : "Every person got an answer.";
  return where ? `But ${where}, ${said}.` : `But ${said}.`;
}

export function why(bundle: Bundle): string {
  if (verdict(bundle).recommended) return "It is a suggestion from a computer model, not a result from real people.";
  const best = bestDesign(bundle);
  const nothing = unproven(bundle, [best]);
  if (nothing) return nothing;
  const unsure = best === today(bundle) && bundle.designs.length > 1
    ? leastSettled(bundle).counts.unsure : counts(bundle, best.id).unsure;
  return unsure * 2 > bundle.bodies.length
    ? "With so many people not sure, no change could be shown to be surely better than today’s kitchen."
    : "No change could be shown to be surely better than today’s kitchen.";
}

/** How many of today's not-sure people the simple body shape alone would keep from a yes. */
export function armAgainstTorso(bundle: Bundle): number {
  const now = today(bundle).id;
  return bundle.bodies.filter((b) => {
    const trial = trialOf(bundle, now, b.id);
    return stateOf(trial) === "unsure" && (trial!.unresolved ?? []).includes(ARM_TORSO);
  }).length;
}

const SEE_THROUGH = "The cabinet is drawn see-through so you can see the cup.";
const DRAWN = "Clothes, hair, colours, finger positions, walking steps, the cup going back to the shelf, the window, decorations and where people wait are illustration.";
export const ILLUSTRATION = `Body shapes, room sizes and arm movements come from the simulation. The computer checked a simpler version of each body than the one drawn. ${SEE_THROUGH} ${DRAWN}`;
export const CREDIT = "Bodies: Google GNM v4 (Apache 2.0).";
/** Where the page has no body surfaces, the figures are not those bodies and must not say so. */
export const STAND_IN = `Room sizes and arm movements come from the simulation. The figures are simple stand-ins, not the body shapes the computer used. ${SEE_THROUGH} ${DRAWN}`;
