// A stored movement between its saved moments, and the steps drawn under it.
import { Matrix4, Quaternion, Vector3 } from "three";
import type { Frame } from "./bundle";
import type { Points, Vec } from "./retarget";

export interface Pose { joints: Points; transforms: Record<string, Matrix4> }

/** The stored motion at `u` of its length: in between two stored frames, or the last one reached. */
export function poseAt(frames: Frame[], u: number, smooth: boolean): Pose {
  const t = frames[0].t + u * (frames[frames.length - 1].t - frames[0].t);
  let i = 0;
  while (i < frames.length - 1 && frames[i + 1].t <= t + 1e-9) i++;
  const a = frames[i], b = frames[Math.min(i + 1, frames.length - 1)];
  const k = smooth && b.t > a.t ? Math.min(Math.max((t - a.t) / (b.t - a.t), 0), 1) : 0;
  const vec = (v: Vec) => new Vector3(...v);
  const joints = Object.fromEntries(Object.entries((a.joints ?? {}) as Points).map(([name, from]) =>
    [name, vec(from).lerp(vec(((b.joints ?? {}) as Points)[name] ?? from), k).toArray() as Vec]));
  const names = new Set([...Object.keys(a.transforms ?? {}), ...Object.keys(b.transforms ?? {})]);
  const parts = (frame: Frame, name: string) => {
    const matrix = new Matrix4();
    const stored = frame.transforms?.[name];
    if (stored) matrix.set(...stored);
    const out = [new Vector3(), new Quaternion(), new Vector3()] as const;
    matrix.decompose(...out);
    return out;
  };
  const transforms = Object.fromEntries([...names].map((name) => {
    const [p, q, s] = parts(a, name), [p2, q2, s2] = parts(b, name);
    return [name, new Matrix4().compose(p.lerp(p2, k), q.slerp(q2, k), s.lerp(s2, k))];
  }));
  return { joints, transforms };
}

const TAKE_SHARE = 0.35;

/**
 * Where in the stored motion the playback is at `u` of its length. Taking the cup out is over in
 * the last few saved moments, so that end is played slower: it gets at least `TAKE_SHARE` of the
 * playback. Only the pace changes.
 */
export function paced(frames: Frame[], cup: string | undefined, u: number): number {
  const moved = frames.findIndex((f) => {
    const m = cup ? f.transforms?.[cup] : undefined;
    return m !== undefined && Math.hypot(m[3], m[7], m[11]) > 0.005;
  });
  if (moved < 1) return u;
  const start = frames[0].t;
  const from = (frames[moved - 1].t - start) / (frames[frames.length - 1].t - start);
  if (1 - from >= TAKE_SHARE) return u;
  const split = 1 - TAKE_SHARE;
  return u <= split ? (u / split) * from : Math.min(from + ((u - split) / TAKE_SHARE) * (1 - from), 1);
}

const STRIDE = 0.46, LIFT = 0.075;

/**
 * The stored legs are rigid, so while the pelvis travels the feet are drawn stepping. This is
 * illustration: it returns the pose's points with the two feet moved, and nothing else.
 */
export function walking(frames: Frame[], u: number, points: Points): Points {
  if (frames.length < 2 || !points.pelvis) return points;
  const pelvis = frames.map((f) => (f.joints as Points | undefined)?.pelvis);
  const along: number[] = [0];
  for (let i = 1; i < frames.length; i++) {
    const a = pelvis[i - 1], b = pelvis[i];
    along.push(along[i - 1] + (a && b ? Math.hypot(b[0] - a[0], b[2] - a[2]) : 0));
  }
  const t = frames[0].t + u * (frames[frames.length - 1].t - frames[0].t);
  let i = 0;
  while (i < frames.length - 2 && frames[i + 1].t <= t) i++;
  const k = Math.min(Math.max((t - frames[i].t) / (frames[i + 1].t - frames[i].t || 1), 0), 1);
  const s = along[i] + (along[i + 1] - along[i]) * k;
  // Which way the pelvis goes, eased from one saved moment to the next, so that a change of
  // direction fades the step out and back in and no foot ever jumps.
  const stretch = (n: number) => {
    const a = pelvis[n], b = pelvis[n + 1];
    const d = a && b ? new Vector3(b[0] - a[0], 0, b[2] - a[2]) : new Vector3();
    return d.lengthSq() < 4e-4 ? d.set(0, 0, 0) : d.normalize();
  };
  const at = (n: number) => stretch(Math.max(n - 1, 0)).add(stretch(Math.min(n, frames.length - 2))).multiplyScalar(0.5);
  const way = at(i).lerp(at(i + 1), k);
  // The steps die away wherever the body stands still, and at both ends.
  let still = Math.min(s, along[along.length - 1] - s);
  for (let n = 1; n < along.length; n++) {
    if (along[n] - along[n - 1] < 0.02) still = Math.min(still, Math.abs(s - along[n]));
  }
  const steady = Math.min(way.length(), 1);
  const strength = Math.min(Math.max(still / (STRIDE * 0.55), 0), 1) * steady;
  if (!strength) return points;
  way.normalize();
  const out = { ...points };
  for (const [side, half] of [["r", 0], ["l", 0.5]] as const) {
    const phase = (s / STRIDE + half) % 1;
    // On the ground the foot stays put while the body passes over it; then it swings through.
    const stance = phase < 0.5;
    const move = (stance ? 0.25 - phase : phase - 0.75) * STRIDE * strength;
    const lift = stance ? 0 : Math.sin((phase - 0.5) * 2 * Math.PI) * LIFT * strength;
    const foot = out[`${side}_foot`];
    out[`${side}_foot`] = [foot[0] + way.x * move, foot[1] + lift, foot[2] + way.z * move];
  }
  return out;
}
