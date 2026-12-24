// Poses a drawn body's skeleton so that it stands on the stored joints. Pure maths: the stored
// pelvis, shoulders, elbows, wrists and hands are the truth; fingers, knees and the head are
// drawing only.
import { Matrix4, Quaternion, Vector3 } from "three";

export type Vec = [number, number, number];
export type Points = Record<string, Vec>;
export interface Rig { names: string[]; parents: number[] }
/** One body standing at rest: where its joints are. */
export interface Skeleton { rig: Rig; at: Vector3[]; index: Record<string, number> }
export interface Solved { q: Quaternion[]; p: Vector3[] }

export const POSE_POINTS = ["pelvis", ...["r", "l"].flatMap((s) =>
  ["shoulder", "elbow", "wrist", "hand", "foot"].map((part) => `${s}_${part}`))];
export const complete = (points: Points | undefined): points is Points =>
  Boolean(points) && POSE_POINTS.every((name) => points![name]);

const FINGERS = ["thumb", "index", "middle", "ring", "pinky"];
/** How far in front of the knuckle the middle of a held thing is. */
export const PALM_DEPTH_M = 0.024;
const UP = new Vector3(0, 1, 0);
const SIDES = [["r", "right", 1], ["l", "left", -1]] as const;

export function skeleton(rig: Rig, joints: ArrayLike<number>): Skeleton {
  return {
    rig,
    at: rig.names.map((_, i) => new Vector3(joints[3 * i], joints[3 * i + 1], joints[3 * i + 2])),
    index: Object.fromEntries(rig.names.map((name, i) => [name, i])),
  };
}

const swing = (from: Vector3, to: Vector3) =>
  new Quaternion().setFromUnitVectors(from.clone().normalize(), to.clone().normalize());

/** The turn that takes direction `a` to `a2`, and as nearly as it can `b` to `b2`. */
function frameTurn(a: Vector3, b: Vector3, a2: Vector3, b2: Vector3): Quaternion {
  const basis = (x: Vector3, y: Vector3) => {
    const e1 = x.clone().normalize();
    const e2 = y.clone().addScaledVector(e1, -y.dot(e1));
    if (e2.lengthSq() < 1e-8) e2.set(e1.y, -e1.x, 0).addScaledVector(e1, -e2.dot(e1));
    e2.normalize();
    return new Matrix4().makeBasis(e1, e2, e1.clone().cross(e2));
  };
  return new Quaternion().setFromRotationMatrix(basis(a2, b2).multiply(basis(a, b).transpose()));
}

/** Which way a hand's palm faces at rest. */
export function palmNormal(body: Skeleton, side: "right" | "left"): Vector3 {
  const at = (name: string) => body.at[body.index[`${side}_hand${name}`]];
  const along = at("_middle_1").clone().sub(at(""));
  const across = at("_pinky_1").clone().sub(at("_index_1"));
  return along.cross(across).multiplyScalar(side === "right" ? 1 : -1).normalize();
}

/** The middle of what a hand holds, at rest: in front of the middle knuckle. */
export function gripRest(body: Skeleton, side: "right" | "left"): Vector3 {
  return body.at[body.index[`${side}_hand_middle_1`]].clone()
    .addScaledVector(palmNormal(body, side), PALM_DEPTH_M);
}

/** Where a point of the rest body is, moved with one joint. */
export function carried(body: Skeleton, solved: Solved, joint: string, point: Vector3): Vector3 {
  const i = body.index[joint];
  return point.clone().sub(body.at[i]).applyQuaternion(solved.q[i]).add(solved.p[i]);
}

/** The way a pose faces, as a turn about the vertical: its shoulder line gives it. */
export function facing(points: Points): Quaternion {
  const right = new Vector3(...points.r_shoulder).sub(new Vector3(...points.l_shoulder));
  return new Quaternion().setFromAxisAngle(UP, Math.atan2(-right.z, right.x));
}

export interface Extras {
  curl?: { r: number; l: number }; // 0 open hand, 1 closed round a handle
  head?: Quaternion; // a turn of the head, in the body's own frame
}

export function solve(body: Skeleton, points: Points, extras: Extras = {}): Solved {
  const { at, index, rig } = body;
  const q: Quaternion[] = rig.names.map(() => new Quaternion());
  const p: Vector3[] = rig.names.map(() => new Vector3());
  const done = new Array<boolean>(rig.names.length).fill(false);
  const point = (name: string) => new Vector3(...points[name]);
  const rest = (a: string, b: string) => at[index[b]].clone().sub(at[index[a]]);
  /** Puts a joint where its parent carries it, turned by `turn`, or with its parent's turn. */
  const place = (name: string, turn?: Quaternion, where?: Vector3) => {
    const i = index[name], parent = rig.parents[i];
    q[i].copy(turn ?? q[parent]);
    p[i].copy(where ?? at[i].clone().sub(at[parent]).applyQuaternion(q[parent]).add(p[parent]));
    done[i] = true;
  };

  const yaw = facing(points);
  const pelvis = point("pelvis");
  place("hips", yaw, pelvis);
  // Lean: from the pelvis to between the shoulders, spread along the spine.
  const restSpine = at[index.right_arm].clone().add(at[index.left_arm]).multiplyScalar(0.5).sub(at[index.hips]);
  const spine = point("r_shoulder").add(point("l_shoulder")).multiplyScalar(0.5).sub(pelvis);
  const torso = swing(restSpine.applyQuaternion(yaw), spine).multiply(yaw);
  place("spine_1", yaw.clone().slerp(torso, 0.4));
  place("spine_2", yaw.clone().slerp(torso, 0.75));
  place("spine_3", torso);
  place("neck", torso.clone().slerp(yaw, 0.35));
  const head = yaw.clone().multiply(extras.head ?? new Quaternion());
  place("head", torso.clone().slerp(head, 0.8));

  const right = new Vector3(1, 0, 0).applyQuaternion(yaw);
  for (const [s, side, sign] of SIDES) {
    // Arm: the stored shoulder, elbow and wrist, exactly.
    const shoulder = point(`${s}_shoulder`), elbow = point(`${s}_elbow`), wrist = point(`${s}_wrist`);
    const clavicle = index[`${side}_shoulder`];
    place(`${side}_shoulder`, torso);
    q[clavicle].premultiply(swing(
      rest(`${side}_shoulder`, `${side}_arm`).applyQuaternion(torso), shoulder.clone().sub(p[clavicle])));

    const upperRest = rest(`${side}_arm`, `${side}_elbow`), foreRest = rest(`${side}_elbow`, `${side}_hand`);
    const upper = elbow.clone().sub(shoulder), fore = wrist.clone().sub(elbow);
    // The elbow is a hinge: it bends the forearm towards the body's front.
    const hingeRest = upperRest.clone().cross(new Vector3(0, 0, -1)).normalize();
    const plain = swing(upperRest.clone().applyQuaternion(torso), upper).multiply(torso);
    const hinge = hingeRest.clone().applyQuaternion(plain);
    const bent = upper.clone().normalize().cross(fore.clone().normalize());
    const bend = bent.length();
    if (bend > 1e-4) {
      // A nearly straight arm says nothing about the twist, so it is taken on gradually.
      const axis = upper.clone().normalize();
      const flat = hinge.clone().addScaledVector(axis, -hinge.dot(axis)).normalize();
      const angle = Math.atan2(flat.clone().cross(bent.normalize()).dot(axis), flat.dot(bent));
      const limited = Math.max(-1.75, Math.min(1.75, angle));
      hinge.applyAxisAngle(axis, limited * Math.min(1, Math.max(0, (bend - 0.12) / 0.45)));
    }
    const upperTurn = frameTurn(upperRest, hingeRest, upper, hinge);
    place(`${side}_arm`, upperTurn, shoulder);
    const foreTurn = swing(foreRest.clone().applyQuaternion(upperTurn), fore).multiply(upperTurn);

    // Hand: the palm faces the body's middle, which is thumb up when reaching forward.
    const grip = gripRest(body, side).sub(at[index[`${side}_hand`]]);
    const palm = palmNormal(body, side);
    const target = point(`${s}_hand`).sub(wrist);
    const wanted = right.clone().multiplyScalar(-sign);
    const simple = swing(grip.clone().applyQuaternion(foreTurn), target).multiply(foreTurn);
    const axis = fore.clone().normalize();
    const flatten = (v: Vector3) => v.addScaledVector(axis, -v.dot(axis));
    const now = flatten(palm.clone().applyQuaternion(simple)), goal = flatten(wanted.clone());
    // Half of the roll is taken by the forearm, so that the wrist does not pinch.
    if (now.lengthSq() > 1e-4 && goal.lengthSq() > 1e-4) {
      const roll = Math.atan2(now.clone().cross(goal).dot(axis), now.dot(goal));
      foreTurn.premultiply(new Quaternion().setFromAxisAngle(axis, roll * 0.5));
    }
    place(`${side}_elbow`, foreTurn, elbow);
    const handTurn = frameTurn(grip, palm, target, wanted);
    place(`${side}_hand`, handTurn, wrist);

    const curl = extras.curl?.[s] ?? 0.25;
    for (const finger of FINGERS) {
      const names = [1, 2, 3, 4].map((n) => `${side}_hand_${finger}_${n}`);
      const along = rest(names[0], names[3]).normalize();
      // Turning about this axis takes the finger towards the palm's side.
      const axis = along.cross(palm).normalize();
      const bends = finger === "thumb" ? [0.05, 0.25, 0.35, 0] : [0.55, 0.85, 0.6, 0];
      const rested = finger === "thumb" ? 0.35 : 1;
      let total = 0;
      names.forEach((name, joint) => {
        total += bends[joint] * (joint === 0 ? curl * rested + (1 - rested) * curl * curl : curl);
        place(name, handTurn.clone().multiply(new Quaternion().setFromAxisAngle(axis, total)));
      });
    }

    // Leg: from the hip to the foot, the knee forward.
    place(`${side}_leg`);
    const hip = p[index[`${side}_leg`]];
    const thigh = rest(`${side}_leg`, `${side}_knee`).length(), shin = rest(`${side}_knee`, `${side}_foot`).length();
    const foot = point(`${s}_foot`);
    const reach = foot.clone().sub(hip);
    const length = Math.min(reach.length(), (thigh + shin) * 0.999);
    reach.normalize();
    const ankle = hip.clone().addScaledVector(reach, length);
    const cosine = (thigh * thigh + length * length - shin * shin) / (2 * thigh * length);
    const out = Math.sqrt(Math.max(0, 1 - cosine * cosine));
    const forward = new Vector3(0, 0, -1).applyQuaternion(yaw);
    forward.addScaledVector(reach, -forward.dot(reach)).normalize();
    const knee = hip.clone().addScaledVector(reach, thigh * cosine).addScaledVector(forward, thigh * out);
    const hingeLeg = new Vector3(1, 0, 0);
    place(`${side}_leg`, frameTurn(rest(`${side}_leg`, `${side}_knee`), hingeLeg, knee.clone().sub(hip), right), hip.clone());
    place(`${side}_knee`, frameTurn(rest(`${side}_knee`, `${side}_foot`), hingeLeg, ankle.clone().sub(knee), right), knee);
    place(`${side}_foot`, yaw, ankle);
    place(`${side}_toe_base`);
  }
  for (let i = 0; i < done.length; i++) if (!done[i]) place(rig.names[i]);
  return { q, p };
}

/** A person standing easy, as points like the stored ones. `sway` varies arms and stance. */
export function standing(body: Skeleton, where: Vector3, turn: number, sway = 0): Points {
  const { at, index } = body;
  const yaw = new Quaternion().setFromAxisAngle(UP, turn);
  const floor = 0.003; // the model's soles sit a few millimetres under its origin
  const pelvis = where.clone().setY(where.y + at[index.hips].y + floor);
  const out: Points = { pelvis: pelvis.toArray() as Vec };
  const length = (a: string, b: string) => at[index[b]].distanceTo(at[index[a]]);
  const offset = (v: Vector3) => v.applyQuaternion(yaw).add(pelvis);
  for (const [s, side, sign] of SIDES) {
    const shoulder = offset(at[index[`${side}_arm`]].clone().sub(at[index.hips]));
    const swayed = 0.03 * Math.sin(sway * 7 + sign);
    const elbow = new Vector3(sign * (0.13 + swayed), -1, 0.05 + swayed).normalize().applyQuaternion(yaw)
      .multiplyScalar(length(`${side}_arm`, `${side}_elbow`)).add(shoulder);
    const down = new Vector3(sign * 0.03, -1, -0.16 + swayed).normalize().applyQuaternion(yaw);
    const wrist = elbow.clone().addScaledVector(down, length(`${side}_elbow`, `${side}_hand`));
    const hand = wrist.clone().addScaledVector(down, gripRest(body, side).distanceTo(at[index[`${side}_hand`]]));
    const foot = new Vector3(sign * (0.11 + 0.02 * Math.sin(sway * 3)), 0, 0).applyQuaternion(yaw).add(where);
    foot.y = where.y + at[index[`${side}_foot`]].y + floor;
    Object.assign(out, {
      [`${s}_shoulder`]: shoulder.toArray(), [`${s}_elbow`]: elbow.toArray(),
      [`${s}_wrist`]: wrist.toArray(), [`${s}_hand`]: hand.toArray(), [`${s}_foot`]: foot.toArray(),
    });
  }
  return out;
}
