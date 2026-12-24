// The scrolling story. The page's scroll position says where in the story the reader is, and
// everything on screen follows from that and from what they have chosen in the last chapter.
import * as THREE from "three";
import type { Attempt, Bundle, Design1 as Design, Frame } from "./bundle";
import { h } from "./dom";
import { paced, poseAt, walking } from "./motion";
import { Person, type Look, type PeopleData } from "./people";
import { complete, standing, type Points } from "./retarget";
import { FLOOR_DROP, boundsOf } from "./set";
import {
  CREDIT, ILLUSTRATION, STAND_IN, STATES, attemptEnd, bestDesign, caption, changeFromToday, counts, incomplete, managedCount,
  noResults, personName, plainName, shortAnswer, stateOf, stateShort, stature, stillUnsure, storyTitle, today, trialOf,
  verdictTitle, why,
} from "./words";
import { World, aim, between, type Camera, type Label, type Quality, type Shot } from "./world";

/** What the reader has chosen. The last chapter and the sections below share it. */
export interface Choice { design: Design; body: string; u: number }

const LAST = 6;
// how long each chapter holds the screen, and how long the camera takes to the next, in screens
const HOLDS = [0.12, 1.05, 0.55, 1.0, 0.55, 0.3];
const TRAVEL = 0.62;
const SECONDS = 9;
const clamp = (v: number, a = 0, b = 1) => Math.min(Math.max(v, a), b);
const ease = (t: number) => { const c = clamp(t); return c * c * (3 - 2 * c); };
const V = (x: number, y: number, z: number) => new THREE.Vector3(x, y, z);
const corners = (min: THREE.Vector3, max: THREE.Vector3) => Array.from({ length: 8 }, (_, i) =>
  V(i & 1 ? max.x : min.x, i & 2 ? max.y : min.y, i & 4 ? max.z : min.z));

export function attemptFor(bundle: Bundle, design: string, body: string): Attempt | undefined {
  const trial = trialOf(bundle, design, body);
  if (stateOf(trial) !== "managed") return undefined;
  const found = trial!.attempts?.find((a) => a.id === trial!.witness) ?? trial!.attempts?.[0];
  return found?.frames.length && complete(found.frames[0].joints as Points) ? found : undefined;
}

/** How far each stored thing of `design` has moved from where today's kitchen has it. */
function offsets(design: Design, base: Design): Record<string, THREE.Vector3> {
  const out: Record<string, THREE.Vector3> = {};
  for (const node of design.scene) {
    const was = base.scene.find((n) => n.id === node.id);
    if (!was) continue;
    const delta = boundsOf(node).min.sub(boundsOf(was).min);
    if (delta.length() > 1e-6) out[node.id] = delta;
  }
  return out;
}

const centimetres = (m: number) => `${Math.round(Math.abs(m) * 1000) / 10} cm`;

export class Story {
  readonly element: HTMLElement;
  private stage = h("div", { className: "s-stage" });
  private sections: HTMLElement[] = [];
  private world?: World;
  private people: Person[] = [];
  private home: Points[] = [];
  private slots: THREE.Vector3[] = [];
  private actor: number;
  private told: Design; // the kitchen of the first attempt
  private best: Design;
  private shownAt = 0;
  private running = 0;
  private last = 0;
  private dirty = true;
  private visible = true;
  private close = true; // the last chapter opens beside the chosen person
  private turn = 0;
  private hover = -1;
  private playing = false;
  private inView = ""; // the kitchen the dock's row was last slid to
  private posed: string[] = [];
  private built = "";
  private lost = false; // the graphics context is gone
  private cup?: string;
  private marked = "";
  private slowFrames = 0;
  private reduced = matchMedia("(prefers-reduced-motion: reduce)");
  private moves: Record<string, THREE.Vector3>[];
  private tag = h("div", { className: "s-tag", hidden: true });
  // the last chapter's controls
  private dockKitchens: HTMLButtonElement[] = [];
  private dockPerson = h("select", { id: "s-person" });
  private dockSaid = h("p", { className: "s-said" });
  private play = h("button", { type: "button", className: "s-play" }, "Play");
  private scrub = h("input", { type: "range", className: "s-scrub", min: "0", max: "1000", step: "1", "aria-label": "Move through the movement" });
  private motionRow = h("div", { className: "s-motion" });
  private viewButton = h("button", { type: "button", className: "s-view" });
  private changeList: HTMLLIElement[] = [];
  private attemptLine = h("p", { className: "s-end" });
  private attemptNote = h("p", { className: "s-small" });
  private dockMoments = h("span");
  private cards: HTMLElement[] = [];
  private illustration: HTMLElement[] = [];

  constructor(private bundle: Bundle, private choice: Choice, private onChoose: () => void) {
    const bodies = bundle.bodies;
    this.actor = bodies.findIndex((b) => b.id === choice.body);
    const managedIn = [today(bundle), ...bundle.designs].find((d) => attemptFor(bundle, d.id, choice.body));
    this.told = managedIn ?? today(bundle);
    this.best = bestDesign(bundle);
    this.cup = today(bundle).scene.find((n) => n.role === "cup")?.id;
    this.moves = bundle.designs.map((d) => offsets(d, today(bundle)));
    this.element = this.words();
    this.attemptLine.textContent = attemptEnd(bundle, this.told.id, choice.body);
    this.close = Boolean(this.frames(choice.design, choice.body));
    this.viewButton.textContent = this.close ? "See everyone" : "Look closer";
    this.notes();
    this.arrange();
  }

  // --- The words ---

  private words(): HTMLElement {
    const { bundle } = this;
    const name = personName(bundle, this.choice.body);
    const tally = counts(bundle, today(bundle).id);
    const change = changeFromToday(bundle);
    const run = bundle.run;
    const chapter = (i: number, side: string, ...children: (Node | string | false | null | Node[])[]) => {
      const card = h("div", { className: `s-card ${side}${i ? " gone" : ""}` }, children.flat());
      this.cards.push(card);
      const section = h("section", { className: `s-chapter s-c${i}`, "data-chapter": String(i), "aria-labelledby": `s-h${i}` },
        h("div", { className: "s-pin" }, card));
      section.style.setProperty("--screens", String(i === LAST ? 1 : HOLDS[i] + TRAVEL));
      this.sections.push(section);
      return section;
    };
    const head = (i: number, text: string | (Node | string)[], tag: "h1" | "h2" = "h2") => h(tag, { id: `s-h${i}` }, text);
    const illustrated = () => {
      const p = h("p", { className: "s-note s-illustration" }, ILLUSTRATION);
      this.illustration.push(p);
      return p;
    };
    const base = today(bundle).id;
    const big = noResults(bundle, base) ? h("p", { className: "s-lead strong" }, "No results stored")
      : h("ul", { className: "s-counts" }, STATES.filter((s) => tally[s]).map((s) =>
        h("li", { className: s }, h("strong", {}, String(tally[s])), h("span", {}, stateShort(bundle, s, base)))));

    this.changeList = bundle.designs.map((d) => h("li", {}, plainName(d.edits_m)));
    const kitchens = h("fieldset", { className: "s-kitchens" }, h("legend", {}, "Kitchen"), bundle.designs.map((d) => {
      const button = h("button", { type: "button", "data-design": d.id, onclick: () => this.choose({ design: d, u: 1 }) },
        h("span", {}, plainName(d.edits_m)), h("small", {}, managedCount(bundle, d.id)));
      this.dockKitchens.push(button);
      return button;
    }));
    this.dockPerson.append(...bundle.bodies.map((b) =>
      h("option", { value: b.id }, `${personName(bundle, b.id)}, ${stature(bundle, b.id).toFixed(2)} m`)));
    this.dockPerson.onchange = () => this.choose({ body: this.dockPerson.value, u: 1 });
    this.scrub.oninput = () => { this.pause(); this.choice.u = Number(this.scrub.value) / 1000; this.changed(); };
    this.play.onclick = () => (this.playing ? this.pause() : this.start());
    this.viewButton.onclick = () => { this.close = !this.close; this.turn = 0; this.changed(); };
    this.motionRow.append(this.play, this.scrub);

    return h("div", { id: "story" }, this.stage,
      chapter(0, "title",
        head(0, storyTitle(bundle), "h1"),
        h("p", { className: "s-lead" }, "A computer simulation. Not tested on real people."),
        h("p", { className: "s-lead strong" }, shortAnswer(bundle)),
        !run.verified && h("p", { className: "s-warning" }, "The results in this file have not been double-checked."),
        Boolean(run.notice) && h("p", { className: "s-warning" }, "This file also carries a warning. It is shown with the results below."),
        Boolean(incomplete(bundle)) && h("p", { className: "s-warning" }, incomplete(bundle)),
        h("p", { className: "s-go" }, h("span", {}, "Scroll to see why"), h("a", { href: "#results" }, "Skip to the results"))),
      chapter(1, "side",
        head(1, `${name} gives it a try.`),
        this.attemptLine,
        this.attemptNote,
        illustrated()),
      chapter(2, "top",
        head(2, `In today’s kitchen`),
        big,
        h("p", {}, "Not sure means the computer couldn’t work it out. It does not mean they can’t.")),
      chapter(3, "side",
        head(3, "So we moved things."),
        h("p", {}, "These are the kitchens in the study, one after another."),
        h("ol", { className: "s-changes" }, this.changeList),
        h("p", { className: "s-small" }, "Dashed lines show where the shelf and cup are today.")),
      chapter(4, "top",
        // each sentence starts its own line where they do not fit on one
        head(4, change.title.split(/(?<=\.) /).flatMap((part, i) => [i ? " " : "", h("span", { className: "s-sentence" }, part)])),
        change.lines.map((line) => h("p", {}, line))),
      chapter(5, "top",
        h("p", { className: "s-lead strong", id: "s-still" }, stillUnsure(bundle)),
        head(5, verdictTitle(bundle)),
        h("p", {}, why(bundle))),
      chapter(6, "dock",
        h("div", { className: "s-dock-head" }, head(6, "Look around"),
          h("span", { className: "s-swipe" }, "Swipe the kitchens sideways for more.")),
        kitchens,
        h("div", { className: "s-row" }, h("label", { htmlFor: "s-person" }, "Person"), this.dockPerson, this.motionRow,
          this.viewButton),
        h("div", { className: "s-foot" }, this.dockSaid,
          h("span", { className: "s-hint" }, "Drag to turn. Click or tap a person."),
          this.real())));
  }

  /** What is drawn from the study and what is only illustration, folded away in the room. */
  private real(): HTMLDetailsElement {
    const note = h("p", { className: "s-note s-illustration" }, ILLUSTRATION);
    this.illustration.push(note);
    return h("details", { className: "s-real", ontoggle: () => this.changed() }, h("summary", {}, "What’s real here?"),
      note, h("p", { className: "s-note" }, `${CREDIT} `, this.dockMoments));
  }

  /** What is said about the stored moments: only reduced motion leaves the rest unfilled. */
  private notes(): void {
    const saved = attemptFor(this.bundle, this.told.id, this.choice.body)?.frames.length;
    const still = this.reduced.matches;
    this.attemptNote.textContent = !saved ? "There is no movement to show for this person."
      : still ? `The computer saved ${saved} moments of this movement.`
        : `Scroll to move through it. The movement between ${saved} saved moments is filled in. Not shown at its real speed.`;
    const shown = this.frames(this.choice.design, this.choice.body);
    // Play is never at the stored speed, reduced motion or not; paced() may change it part way too.
    this.dockMoments.textContent = !shown ? ""
      : `The computer saved ${shown.length} moments of this movement${still ? "." : "; the rest is filled in."} ${
        paced(shown, this.cup, 0.5) === 0.5 ? "Not shown at its real speed." : "The speed is changed: faster at first, slower as the cup comes out."}`;
  }

  // --- Scroll ---

  /** Where in the story the top of the window is: chapter + half for holding, half for travel. */
  private place(): number {
    const vh = window.innerHeight;
    // the label that stays on top covers the first few pixels of the window
    const bar = parseFloat(getComputedStyle(this.stage).top) || 0;
    let at = 0;
    for (let i = 0; i <= LAST; i++) {
      const top = this.sections[i].getBoundingClientRect().top - bar;
      if (top > 0.5) break;
      if (i === LAST) return LAST;
      const hold = HOLDS[i] * vh, travel = TRAVEL * vh, past = -top;
      at = past <= hold ? i + 0.5 * (hold ? past / hold : 1) : i + 0.5 + 0.5 * clamp((past - hold) / travel);
    }
    return at;
  }

  private target(): number {
    const at = this.place();
    if (!this.reduced.matches) return at;
    // No glides: each chapter is one still view.
    const chapter = Math.floor(at + 0.25);
    return Math.min(chapter, LAST) + (chapter >= LAST ? 0 : 0.5);
  }

  private wake = () => {
    if (!this.running && this.world) this.running = requestAnimationFrame(this.tick);
  };

  private changed(): void {
    this.dirty = true;
    this.wake();
  }

  private tick = (now: number) => {
    this.running = 0;
    if (!this.visible || this.lost || document.hidden) return;
    const real = this.last ? (now - this.last) / 1000 : 0;
    this.last = now;
    const dt = Math.min(real || 0.016, 0.25);
    const target = this.target();
    const gap = target - this.shownAt;
    const gliding = !this.reduced.matches && Math.abs(gap) > 0.003;
    const next = gliding ? this.shownAt + gap * (1 - Math.exp(-dt * 7)) : target;
    const moved = next !== this.shownAt;
    this.shownAt = next;
    if (this.playing) {
      this.choice.u = Math.min(this.choice.u + dt / SECONDS, 1);
      if (this.choice.u >= 1) this.pause();
      this.dirty = true;
    }
    if (moved || this.dirty) {
      // Several slow frames in a row lower the quality once.
      this.slowFrames = real > 0.04 && real < 1 ? this.slowFrames + 1 : 0;
      if (this.slowFrames > 12) { this.slowFrames = 0; this.world!.slow(); }
      this.dirty = false;
      this.draw();
    }
    if (gliding || this.playing) this.running = requestAnimationFrame(this.tick);
    else this.last = 0;
  };

  // --- The 3D ---

  private across = 0;

  /** Stands the crowd in loose, staggered rows beyond the aisle. Those who managed it or could not
   *  reach in any kitchen wait nearest the kitchen, where nobody hides them. A place is kept
   *  through the whole story, and it is illustration. A tall screen gets narrower, deeper rows. */
  private arrange(): boolean {
    const across = window.innerWidth / window.innerHeight < 0.82 ? 6 : 10;
    if (across === this.across) return false;
    this.across = across;
    const { bundle } = this;
    const n = bundle.bodies.length;
    const states = (i: number) => bundle.designs.map((d) => stateOf(trialOf(bundle, d.id, bundle.bodies[i].id)));
    const all = Array.from({ length: n }, (_, i) => i);
    const marked = (i: number) => states(i).some((state) => state === "managed" || state === "reach");
    // Today's results and the others take turns, so that no colour bunches up.
    const now = all.filter((i) => marked(i) && ["managed", "reach"].includes(states(i)[bundle.designs.indexOf(today(bundle))]));
    const later = all.filter((i) => marked(i) && !now.includes(i));
    const notable: number[] = [];
    for (let k = 0; k < Math.max(now.length, later.length); k++) {
      for (const list of [now, later]) if (k < list.length) notable.push(list[k]);
    }
    if (notable.includes(this.actor)) notable.splice(notable.indexOf(this.actor), 1);
    notable.splice(Math.min(2, notable.length), 0, this.actor);
    const seats: (number | undefined)[] = new Array(n);
    const front = Math.min(across, n);
    const first = notable.slice(0, front);
    first.forEach((body, k) => { seats[Math.floor(((k + 0.5) * front) / first.length)] = body; });
    // what does not fit in front waits in the gaps of the second row
    notable.slice(front).forEach((body, k) => {
      const seat = across + ((2 * k + 1) % across);
      seats[seat < n && seats[seat] === undefined ? seat : seats.findIndex((v, at) => at >= across && v === undefined)] = body;
    });
    const rest = all.filter((i) => !seats.includes(i));
    for (let slot = 0; slot < n; slot++) {
      const body = seats[slot] ?? rest.shift()!;
      const row = Math.floor(slot / across), col = slot % across;
      const count = Math.min(across, n - row * across);
      const x = (col - (count - 1) / 2) * 0.64 + (row % 2 ? 0.17 : -0.15) + 0.03 * Math.sin(body * 2.3);
      this.slots[body] = V(x, -FLOOR_DROP, 3.3 + row * 0.8 + 0.035 * x * x + (row ? 0.07 : 0.03) * Math.sin(body * 5.1));
    }
    return true;
  }

  private crowdBox(low: number, high: number): THREE.Vector3[] {
    const box = new THREE.Box3().setFromPoints(this.slots);
    return corners(V(box.min.x - 0.3, low, box.min.z - 0.15), V(box.max.x + 0.3, high, box.max.z + 0.2));
  }

  /** Builds the 3D. Throws when WebGL cannot start. */
  start3d(data: PeopleData | null, quality: Quality | null): void {
    const found = new Map(data?.bodies.map((b) => [b.id, { ...b, step: data.step_m }]));
    const every = this.bundle.bodies.every((b) => found.has(b.id));
    if (!every) this.illustration.forEach((p) => { p.textContent = STAND_IN; });
    this.people = this.bundle.bodies.map((b, i) =>
      new Person(i, b.measurements_m!.stature, every ? found.get(b.id) : undefined));
    this.standUp();
    this.world = new World(this.stage, this.people, quality);
    this.stage.append(this.tag);
    this.listen();
    this.shownAt = this.target();
    this.draw();
    this.stage.dataset.figures = every ? "bodies" : "stand-ins";
  }

  private standUp(): void {
    this.home = this.people.map((person, i) =>
      standing(person.body, this.slots[i], 0.16 * Math.sin(i * 3.7), i));
    this.posed = [];
  }

  private frames(design: Design, body: string): Frame[] | undefined {
    return attemptFor(this.bundle, design.id, body)?.frames;
  }

  /** The pose at this point of the playback. */
  private poseOf(frames: Frame[], u: number) {
    return poseAt(frames, paced(frames, this.cup, u), !this.reduced.matches);
  }

  /** A walk from a person's place in the crowd to a stored pose, or back. It is illustration. */
  private path(i: number, to: Points): Frame[] {
    const person = this.people[i];
    const from = this.slots[i];
    const end = V(to.pelvis[0], 0, to.pelvis[2]);
    const curve = new THREE.CatmullRomCurve3([from, V(from.x - 0.15, -FLOOR_DROP, 2.75), V(end.x - 0.25, 0, Math.max(end.z + 0.7, 1.7)), end]);
    const steps = 16, length = curve.getLength();
    const frames: Frame[] = [];
    for (let k = 0; k <= steps; k++) {
      const t = k / steps;
      const at = curve.getPointAt(t), way = curve.getTangentAt(t);
      at.y = at.z > 3.05 ? -FLOOR_DROP : 0;
      const turn = k === 0 ? 0.16 * Math.sin(i * 3.7) : Math.atan2(-way.x, -way.z);
      const joints = k === steps ? to : k === 0 ? this.home[i] : standing(person.body, at, turn, i);
      frames.push({ t: t * length, joints, transforms: {} } as unknown as Frame);
    }
    return frames;
  }

  private pose(i: number, points: Points, key: string, curl = { r: 0.25, l: 0.25 }): boolean {
    if (this.posed[i] === key) return false;
    this.posed[i] = key;
    this.people[i].pose(points, { curl });
    return true;
  }

  /** Where the screen is free above the last chapter's controls, -1..1 from the bottom. */
  private aboveDock(): number {
    const dock = this.cards[LAST].offsetHeight + 16;
    return clamp(-1 + (2 * dock) / Math.max(this.stage.clientHeight, 1) + 0.03, -0.9, 0.3);
  }

  /** What a camera must keep in view of the person at this pose. */
  private attemptPoints(i: number, at: Points = this.people[i].points!): THREE.Vector3[] {
    const [x, , z] = at.pelvis;
    const tall = stature(this.bundle, this.bundle.bodies[i].id);
    return [...corners(V(x - 0.32, 0.15, z - 0.2), V(x + 0.32, tall + 0.12, z + 0.2)), V(...at.r_hand)];
  }

  private shot(chapter: number, l: number, aspect: number): Camera {
    const tall = aspect < 0.82;
    const rect = (wide: Shot["rect"], narrow: Shot["rect"]) => (tall ? narrow : wide);
    const wall = [V(-1.95, 2.5, 0), V(1.95, 2.5, 0)];
    const cabinet = corners(V(-0.55, 0.86, 0), V(0.45, 2.25, 0.4));
    const attempt = (u: number) => {
      const i = chapter === LAST ? this.bundle.bodies.findIndex((b) => b.id === this.choice.body) : this.actor;
      const frames = this.frames(chapter === LAST ? this.choice.design : this.told, this.bundle.bodies[i].id);
      return frames ? [...this.attemptPoints(i, this.poseOf(frames, u).joints), ...cabinet] : cabinet;
    };
    const turned = (from: THREE.Vector3) => from.applyAxisAngle(V(0, 1, 0), this.turn);
    switch (chapter) {
      case 0:
        return aim({
          from: tall ? V(0, 0.55, 1) : V(0, 0.34, 1), fov: 26,
          points: [...this.crowdBox(0.85, 1.9), ...(tall ? [V(-1, 2.5, 0), V(1, 2.5, 0)] : wall)],
          rect: rect([-1.02, -1.16, 1.02, 0.4], [-1.1, -1.06, 1.1, 0.36]),
        }, aspect, 0.8);
      case 1: {
        const u = clamp((l - 0.04) / 0.86);
        return aim({
          // round to the side as the cup comes out, so that it is seen leaving the cabinet
          from: V(0.8, 0.3, 0.55).lerp(V(1, 0.3, 0.27), ease((u - 0.62) / 0.3)), fov: 30, points: attempt(u),
          rect: rect([-0.2, -0.9, 0.96, 0.9], [-0.94, -0.12, 0.94, 0.94]),
        }, aspect, 0.55);
      }
      case 2:
      case 4:
        return aim({
          from: tall ? V(0.02, 0.76, -0.62) : V(0.03, 0.56, -0.8), fov: 30, points: this.crowdBox(0, 1.82),
          rect: rect([-0.98, -0.97, 0.98, 0.36], [-1.02, -0.94, 1.02, 0.44]),
        }, aspect, 0.55);
      case 3:
        return aim({
          from: V(0.56, 0.2, 0.8), fov: 28, points: corners(V(-0.34, 1.3, 0), V(0.4, 2.23, 0.5)),
          rect: rect([-0.12, -0.82, 0.9, 0.86], [-0.9, -0.14, 0.9, 0.95]),
        }, aspect, 0.7);
      case 5:
        return aim({
          from: V(0.12, 0.5, 0.86), fov: 30, points: [...this.crowdBox(0.2, 1.85), ...wall],
          rect: rect([-1.08, -1.22, 1.08, 0.44], [-1.04, -0.9, 1.04, 0.2]),
        }, aspect, 0.7);
      default: {
        // the picture has whatever the dock leaves free
        const free = this.aboveDock();
        return this.close
          ? aim({
            from: turned(V(0.66, 0.34, 0.66)), fov: 30, points: attempt(this.choice.u),
            rect: rect([-0.9, free, 0.9, 0.95], [-0.95, free, 0.95, 0.96]),
          }, aspect, 0.3)
          : aim({
            from: turned(V(0.34, 0.66, 0.68)), fov: 30,
            points: [...this.crowdBox(0, 1.8), V(-1.6, 2.3, 0), V(1.6, 2.3, 0), V(0, 0, 0.5)],
            rect: rect([-0.96, free, 0.96, 0.95], [-1.0, free, 1.0, 0.96]),
          }, aspect, 0.3);
      }
    }
  }

  /** Each chapter's words hold while it does, and give way half way to the next. */
  private fade(at: number): void {
    this.cards.forEach((card, i) => {
      const before = i - at, after = at - (i + 0.5);
      const shown = i === LAST ? clamp((at - (LAST - 0.18)) / 0.18) : clamp(1 - Math.max(before / 0.16, after / 0.16, 0));
      card.style.opacity = String(Math.round(shown * 100) / 100);
      card.style.translate = shown < 1 ? `0 ${Math.round((1 - shown) * (before > 0 ? 24 : -24))}px` : "";
      card.classList.toggle("gone", shown < 0.05);
    });
  }

  /** Everything on screen, from the story position and the reader's choices. */
  private draw(): void {
    const world = this.world!;
    const { bundle } = this;
    const at = this.shownAt;
    const chapter = Math.min(Math.floor(at + 1e-6), LAST);
    const part = at - chapter;
    const l = clamp(part * 2), f = clamp(part * 2 - 1);
    const near = f > 0.5 ? chapter + 1 : chapter; // the chapter whose things are on screen
    const nl = near === chapter ? l : 0;
    const base = today(bundle);
    const still = this.reduced.matches;
    let moved = false;
    const labels: Label[] = [];

    // The kitchen and what has moved in it.
    const design = near === 1 ? this.told : near === LAST ? this.choice.design : base;
    if (this.built !== design.id) {
      world.kitchen(design);
      this.built = design.id;
      moved = true;
    }
    let transforms: Record<string, THREE.Matrix4> = {};
    let slide: Record<string, THREE.Vector3> = {};
    const open = () => {
      const frames = this.frames(this.told, bundle.bodies[this.actor].id);
      if (!frames) return {};
      const end = poseAt(frames, 1, false).transforms;
      return Object.fromEntries(["door", "handle"].flatMap((id) => (end[id] ? [[id, end[id]]] : [])));
    };
    const bestAt = bundle.designs.indexOf(this.best);
    let marks = "";
    if (near === 3) {
      // Through the stored kitchens in their stored order, resting at each.
      const k = nl * (bundle.designs.length - 1) * 1.08;
      const i = Math.min(Math.floor(k), bundle.designs.length - 1);
      const j = Math.min(i + 1, bundle.designs.length - 1);
      const mix = ease((k - i - 0.45) / 0.55);
      for (const id of new Set([...Object.keys(this.moves[i]), ...Object.keys(this.moves[j])])) {
        slide[id] = (this.moves[i][id] ?? V(0, 0, 0)).clone().lerp(this.moves[j][id] ?? V(0, 0, 0), mix);
      }
      transforms = open();
      const shown = mix > 0.5 ? j : i;
      this.changeList.forEach((item, n) => {
        if (n === shown) item.setAttribute("aria-current", "true");
        else item.removeAttribute("aria-current");
      });
      marks = this.measure(shown, mix === 0 || mix === 1, labels);
    } else if (near === 4 || near === 5) {
      slide = this.moves[bestAt];
      // seen from behind the wall, an open door would only poke over its top
      if (near === 5) transforms = open();
    } else if (near === LAST && this.close && this.choice.design !== base) {
      marks = "ghost";
    }

    // Who is where, in what colours.
    const chosen = bundle.bodies.findIndex((b) => b.id === this.choice.body);
    let inKitchen = -1;
    const sweep = near < 2 ? 0 : near === 2 ? (still ? 1 : clamp((at - 1.8) / 0.5)) : 1;
    const gain = near < 4 ? 0 : near === 4 ? (still ? 1 : clamp((nl - 0.15) / 0.6)) : 1;
    const change = changeFromToday(bundle);

    this.people.forEach((_, i) => {
      const id = bundle.bodies[i].id;
      let points = this.home[i];
      let key = "home";
      let curl = { r: 0.25, l: 0.25 };

      if (i === this.actor && chapter < 2) {
        const frames = this.frames(this.told, id);
        if (frames) {
          const first = poseAt(frames, 0, false).joints;
          if (chapter === 0 && f > 0 && !still) {
            const way = this.path(i, first);
            points = walking(way, ease(f), poseAt(way, ease(f), true).joints);
            key = `in${f.toFixed(3)}`;
          } else if (chapter === 1 && f > 0.02 && !still) {
            // back to their place
            const end = poseAt(frames, 1, false);
            const way = this.path(i, end.joints).reverse();
            way.forEach((frame, n) => { frame.t = (n * way.length) / way.length; });
            points = walking(way, ease(f), poseAt(way, ease(f), true).joints);
            key = `out${f.toFixed(3)}`;
            // the door stays open behind them; the cup goes back to where it is stored
            if (f <= 0.5) transforms = open();
          } else if (chapter === 1 || (chapter === 0 && still && near === 1)) {
            const u = still ? 1 : clamp((l - 0.04) / 0.86);
            const at = paced(frames, this.cup, u);
            const pose = poseAt(frames, at, true);
            points = walking(frames, at, pose.joints);
            transforms = pose.transforms;
            curl = this.grip(points, design, transforms);
            key = `told${u.toFixed(4)}`;
          }
          if (key !== "home") inKitchen = i;
          // said once it has been seen
          this.attemptLine.classList.toggle("later", !(near === 1 && (chapter > 1 || still || nl > 0.9)));
        }
      }
      if (near === LAST && i === chosen) {
        const frames = this.frames(this.choice.design, id);
        if (frames) {
          const pose = this.poseOf(frames, this.choice.u);
          points = still ? pose.joints : walking(frames, paced(frames, this.cup, this.choice.u), pose.joints);
          transforms = pose.transforms;
          curl = this.grip(points, design, transforms);
          key = `${this.choice.design.id}:${this.choice.u.toFixed(4)}`;
          inKitchen = i;
        }
      }
      if (this.pose(i, points, key, curl)) moved = true;

      // Colours: own clothes, then today's results, then the best kitchen's.
      let look: Look = "own", mix = 0, glow = 0;
      const feet = V(points.pelvis[0], key === "home" ? -FLOOR_DROP : 0, points.pelvis[2]);
      if (near === 2 || near === 3) {
        look = stateOf(trialOf(bundle, base.id, id));
        mix = near === 3 ? 1 : clamp((sweep * 1.5 - (this.slots[i].x + 3.1) / 6.2) * 3);
      } else if (near === 4 || near === 5) {
        const was = stateOf(trialOf(bundle, base.id, id)), now = stateOf(trialOf(bundle, this.best.id, id));
        look = was !== now && gain > 0.5 ? now : was;
        mix = was === now ? 1 : Math.abs(gain - 0.5) * 2;
        if (change.gained.includes(id) && near === 4) glow = still ? 0.35 : 0.9 * Math.sin(Math.PI * clamp(gain, 0, 0.85));
      } else if (near === LAST) {
        look = stateOf(trialOf(bundle, this.choice.design.id, id));
        mix = 1;
        glow = i === chosen ? 0.55 : i === this.hover ? 0.3 : 0;
        // the one being watched keeps their own clothes, so they read as a person
        if (inKitchen === i) look = "own";
      }
      world.result(i, look, mix, glow, inKitchen === i && near === LAST ? undefined : feet);
    });

    world.moveNodes(transforms, slide);
    if (JSON.stringify(transforms) + JSON.stringify(slide) !== this.marked.split("|")[0]) moved = true;
    const marked = `${JSON.stringify(transforms) + JSON.stringify(slide)}|${marks}:${design.id}`;
    if (marked.split("|")[1] !== this.marked.split("|")[1]) this.marks(marks, design, slide);
    this.marked = marked;

    // Names.
    if (near === LAST && chosen >= 0) {
      for (const i of new Set([chosen, this.hover])) {
        if (i < 0) continue;
        const id = bundle.bodies[i].id;
        labels.push({
          kind: "name", at: this.people[i].tag(),
          text: `${personName(bundle, id)}, ${stature(bundle, id).toFixed(2)} m, ${stateShort(bundle, stateOf(trialOf(bundle, this.choice.design.id, id)), this.choice.design.id, id)}`,
        });
      }
    }
    if (near === 1 && inKitchen >= 0) {
      labels.push({ kind: "name", at: this.people[inKitchen].tag(), text: personName(bundle, bundle.bodies[inKitchen].id) });
    }
    world.setLabels(labels);
    if (near === LAST) this.dock();
    this.stage.classList.toggle("interactive", near === LAST);
    // the picture is only something to reach by keyboard where it can be turned
    if (near === LAST) world.canvas.tabIndex = 0;
    else world.canvas.removeAttribute("tabindex");

    const aspect = this.stage.clientWidth / Math.max(this.stage.clientHeight, 1);
    const from = this.shot(chapter, 1, aspect);
    const view = f > 0 && chapter < LAST
      ? between(from, this.shot(chapter + 1, 0, aspect), ease(f), chapter === 0 ? 0.9 : 0.35)
      : this.shot(chapter, l, aspect);
    // Nobody waiting stands against the lens in the kitchen, or cut in two by the screen's edge. In
    // the room, people stay in the picture unless they would stand in front of the one being watched.
    const watched = near === LAST && this.close && inKitchen >= 0;
    const subject = watched ? world.onScreen(view, this.attemptPoints(inKitchen)) : undefined;
    const reach = watched ? Math.hypot(view.position.x - view.target.x, view.position.z - view.target.z) : 0;
    this.people.forEach((person, i) => {
      let shown = true;
      if (i !== inKitchen && (near === 1 || watched)) {
        const at = this.slots[i];
        const away = Math.hypot(at.x - view.position.x, at.z - view.position.z);
        const box = world.onScreen(view, [V(at.x - 0.3, 0, at.z), V(at.x + 0.3, 0, at.z),
          V(at.x, person.stature + 0.05, at.z)]);
        if (near === 1) shown = away > 2.4 && !(chapter === 1 && f < 0.05 && box.min.x < -0.95);
        // a head that only peeps over the controls reads as a stray shape
        else shown = away > 1.3 && box.max.y > this.aboveDock() + 0.3 && !(away < reach + 0.3 && box.intersectsBox(subject!));
      }
      if (person.group.visible !== shown) { person.group.visible = shown; moved = true; }
    });
    world.render(view, moved);
    this.fade(at);
    this.stage.dataset.at = at.toFixed(2);
    this.stage.dataset.quality = world.quality;
  }

  /** How closed the drawn fingers are: closed where a hand is at the handle or the cup. */
  private grip(points: Points, design: Design, transforms: Record<string, THREE.Matrix4>) {
    const things = design.scene.filter((n) => n.role === "cup" || n.role === "handle").map((n) => {
      const centre = boundsOf(n).getCenter(new THREE.Vector3());
      return transforms[n.id] ? centre.applyMatrix4(transforms[n.id]) : centre;
    });
    const near = (hand: [number, number, number]) => {
      const p = V(...hand);
      const gap = Math.min(...things.map((t) => t.distanceTo(p)));
      return 0.25 + 0.6 * clamp((0.2 - gap) / 0.14);
    };
    return { r: near(points.r_hand), l: near(points.l_hand) };
  }

  /** Measuring lines and their words, for the kitchen at `index` against today's. */
  private measure(index: number, settled: boolean, labels: Label[]): string {
    const design = this.bundle.designs[index], base = today(this.bundle);
    if (design === base) return "";
    if (!settled) return "ghost";
    for (const [id, delta] of Object.entries(this.moves[index])) {
      const node = base.scene.find((n) => n.id === id)!;
      const box = boundsOf(node);
      // one label for each way the thing moved
      if (node.role === "shelf" && Math.abs(delta.y) > 1e-4) {
        labels.push({ kind: "measure", text: `${centimetres(delta.y)} ${delta.y < 0 ? "lower" : "higher"}`,
          at: V(box.max.x + 0.11, box.max.y + delta.y / 2, box.max.z) });
      }
      if (node.role === "cup" && Math.abs(delta.z) > 1e-4) {
        labels.push({ kind: "measure", text: `${centimetres(delta.z)} ${delta.z > 0 ? "forward" : "back"}`,
          at: V(box.max.x + 0.09, box.max.y + delta.y + 0.075, (box.min.z + box.max.z) / 2 + delta.z / 2) });
      }
    }
    return `measure${index}`;
  }

  private marks(marks: string, design: Design, slide: Record<string, THREE.Vector3>): void {
    const base = today(this.bundle);
    const shown = marks.startsWith("measure") ? this.bundle.designs[Number(marks.slice(7))] : undefined;
    const moves = shown ? this.moves[this.bundle.designs.indexOf(shown)]
      : marks ? (design === base ? slide : offsets(design, base)) : {};
    const ghosts = marks ? base.scene.filter((n) => (n.role === "shelf" || n.role === "cup")) : [];
    const measures = !shown ? [] : Object.entries(moves).flatMap(([id, delta]) => {
      const node = base.scene.find((n) => n.id === id)!;
      const box = boundsOf(node);
      if (node.role === "shelf" && Math.abs(delta.y) > 1e-4) {
        const from = V(box.max.x - 0.02, box.max.y, box.max.z + 0.012);
        return [{ from, to: from.clone().setY(box.max.y + delta.y) }];
      }
      if (node.role === "cup" && Math.abs(delta.z) > 1e-4) {
        const from = V((box.min.x + box.max.x) / 2, box.max.y + delta.y + 0.03, (box.min.z + box.max.z) / 2);
        return [{ from, to: from.clone().setZ(from.z + delta.z) }];
      }
      return [];
    });
    this.world!.marks(ghosts, measures);
  }

  // --- The last chapter ---

  private dock(): void {
    const { bundle, choice } = this;
    this.dockKitchens.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.design === choice.design.id)));
    if (this.inView !== choice.design.id) {
      // where the kitchens slide sideways, bring the chosen one into sight
      const button = this.dockKitchens.find((b) => b.dataset.design === choice.design.id)!, row = button.parentElement!;
      row.scrollLeft += button.getBoundingClientRect().left - row.getBoundingClientRect().left;
      this.inView = choice.design.id;
    }
    this.dockPerson.value = choice.body;
    const frames = this.frames(choice.design, choice.body);
    this.motionRow.hidden = !frames || frames.length < 2;
    this.scrub.value = String(Math.round(choice.u * 1000));
    this.scrub.setAttribute("aria-valuetext", `${Math.round(choice.u * 100)} percent of the way through`);
    this.notes();
    const said = caption(bundle, choice.design.id, choice.body)
      + (stateOf(trialOf(bundle, choice.design.id, choice.body)) === "managed" ? "" : " There is no movement to show, so they stay in the crowd.");
    if (this.dockSaid.textContent !== said) this.dockSaid.textContent = said;
    this.viewButton.textContent = this.close ? "See everyone" : "Look closer";
  }

  choose(change: Partial<Choice>): void {
    this.pause();
    const newBody = change.body !== undefined && change.body !== this.choice.body;
    Object.assign(this.choice, change);
    if (newBody || change.design) {
      // Look closer at someone with a movement; keep the crowd in view otherwise.
      this.close = Boolean(this.frames(this.choice.design, this.choice.body));
      this.turn = 0;
    }
    this.onChoose();
    this.changed();
  }

  private pause(): void {
    this.playing = false;
    this.play.textContent = "Play";
  }

  private start(): void {
    if (this.choice.u >= 1) this.choice.u = 0;
    this.playing = true;
    this.close = true;
    this.play.textContent = "Pause";
    this.changed();
  }

  /** Brings the room, with the current choice, onto the screen. */
  visit(): void {
    this.sections[LAST].scrollIntoView({ behavior: this.reduced.matches ? "auto" : "smooth" });
  }

  private listen(): void {
    const world = this.world!;
    const canvas = world.canvas;
    canvas.setAttribute("aria-label",
      "3D picture of the kitchen and the people, following the story. In the last part, use left and right arrow keys to turn, or choose a person from the list.");
    canvas.style.touchAction = "pan-y"; // a finger still scrolls the page
    const interactive = () => this.stage.classList.contains("interactive");
    let drag: { x: number; y: number; turn: number; moved: boolean } | undefined;
    canvas.addEventListener("pointerdown", (event) => {
      if (!interactive()) return;
      drag = { x: event.clientX, y: event.clientY, turn: this.turn, moved: false };
      canvas.setPointerCapture(event.pointerId);
    });
    canvas.addEventListener("pointermove", (event) => {
      if (!interactive()) return;
      if (drag) {
        drag.moved ||= Math.hypot(event.clientX - drag.x, event.clientY - drag.y) > 6;
        if (drag.moved) {
          this.turn = clamp(drag.turn - (event.clientX - drag.x) * 0.005, -1.4, 0.8);
          this.changed();
        }
        return;
      }
      const hover = world.pick(event.clientX, event.clientY);
      if (hover !== this.hover) {
        this.hover = hover;
        canvas.style.cursor = hover >= 0 ? "pointer" : "grab";
        this.changed();
      }
    });
    canvas.addEventListener("pointerup", (event) => {
      if (drag && !drag.moved) {
        const i = world.pick(event.clientX, event.clientY);
        if (i >= 0) this.choose({ body: this.bundle.bodies[i].id, u: 1 });
      }
      drag = undefined;
    });
    canvas.addEventListener("pointercancel", () => { drag = undefined; });
    canvas.addEventListener("keydown", (event) => {
      if (!interactive() || (event.key !== "ArrowLeft" && event.key !== "ArrowRight")) return;
      event.preventDefault();
      this.turn = clamp(this.turn + (event.key === "ArrowLeft" ? -0.15 : 0.15), -1.4, 0.8);
      this.changed();
    });
    // Without its context there is no picture: the words stand as they do with no 3D.
    canvas.addEventListener("webglcontextlost", (event) => {
      event.preventDefault(); // so that it can come back
      this.pause();
      this.lost = true;
      this.element.classList.add("no3d");
    });
    canvas.addEventListener("webglcontextrestored", () => {
      this.lost = false;
      this.element.classList.remove("no3d");
      world.restore();
      this.changed();
    });
    // A control reached by keyboard brings its chapter on screen.
    this.element.addEventListener("focusin", (event) => {
      const card = (event.target as HTMLElement).closest(".s-card.gone");
      if (card) this.sections[this.cards.indexOf(card as HTMLElement)].scrollIntoView();
    });
    addEventListener("scroll", this.wake, { passive: true });
    addEventListener("resize", () => {
      if (this.arrange()) this.standUp();
      this.changed();
    });
    this.reduced.addEventListener("change", () => { this.notes(); this.changed(); });
    document.addEventListener("visibilitychange", this.wake);
    // Nothing is drawn while the story is off the screen.
    new IntersectionObserver(([entry]) => {
      this.visible = entry.isIntersecting;
      if (this.visible) this.changed();
    }).observe(this.element);
  }
}
