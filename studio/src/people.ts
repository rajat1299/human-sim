// The people as drawn: each GNM body's own surface where the page carries it, dressed, and a
// plain capsule figure where it does not. No figure is ever drawn without clothes.
import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import topology from "../assets/people.json";
import { PALM_DEPTH_M, carried, gripRest, skeleton, solve, type Extras, type Points, type Rig, type Skeleton, type Solved } from "./retarget";

export const RIG: Rig = { names: topology.joint_names, parents: topology.parents };

export interface PeopleData { step_m: number; bodies: { id: string; positions: string; joints: string }[] }

const bytes = (text: string) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

export function metres(text: string, step: number): Float32Array {
  const raw = bytes(text), view = new DataView(raw.buffer);
  return Float32Array.from({ length: raw.length / 2 }, (_, i) => view.getInt16(i * 2, true) * step);
}

interface Shared { index: Uint16Array; bones: Uint8Array; weights: Uint8Array; flags: Uint8Array; neighbours: number[][] }
let shared: Shared | undefined;
function topo(): Shared {
  if (shared) return shared;
  const index = new Uint16Array(bytes(topology.triangles).buffer);
  const sets = Array.from({ length: topology.vertex_count }, () => new Set<number>());
  for (let i = 0; i < index.length; i += 3) {
    for (let e = 0; e < 3; e++) {
      const a = index[i + e], b = index[i + (e + 1) % 3];
      sets[a].add(b);
      sets[b].add(a);
    }
  }
  return (shared = {
    index, bones: bytes(topology.bones), weights: bytes(topology.weights), flags: bytes(topology.flags),
    neighbours: sets.map((s) => [...s]),
  });
}

const clamp = (v: number) => Math.min(Math.max(v, 0), 1);
const ramp = (v: number, width: number) => clamp(v / width);

export type Hair = "cropped" | "full" | "bob" | "bun" | "curly" | "bald";
const STYLES: Hair[] = ["cropped", "full", "bob", "bun", "curly", "bald"];
export interface Outfit { top: number; trousers: number; shoes: number; skin: number; hair: number; line: number; drop: number; style: Hair }
const TOPS = [0x5d7a93, 0x7f9a78, 0xc0785a, 0xd9c5a0, 0x55637e, 0x9a6f86, 0x5e8f86, 0xd09a4e, 0xe4ddd0, 0x8b6f5c, 0x4f7f8c, 0xb4584c];
const TROUSERS = [0x36425a, 0x54483f, 0x676d59, 0x33353c, 0x877560, 0x4a5563, 0xa89880, 0x3f4a44];
const SHOES = [0x2c2724, 0x6b4a35, 0xddd6c8, 0x3d4a66, 0x7a3f32, 0x4b4d52];
const SKINS = [0xf2c9a8, 0xe5b08a, 0xc98d68, 0xa96c47, 0x80503a, 0x5d3a28, 0xdba37a, 0x8f5d40];
const HAIR = [0x231a15, 0x3f2a1c, 0x6e4a2c, 0x9a7446, 0xbd9a63, 0x4a3020, 0x141212, 0x7c3f24];

/** Illustration only: assigned by the person's place in the list, never from the body. */
export function outfit(i: number): Outfit {
  return {
    top: TOPS[(i * 5 + 1) % TOPS.length], trousers: TROUSERS[(i * 3 + 2) % TROUSERS.length],
    shoes: SHOES[(i * 7) % SHOES.length], skin: SKINS[(i * 3) % SKINS.length], hair: HAIR[(i * 5 + 3) % HAIR.length],
    line: 0.052 + 0.012 * ((i * 7) % 3), drop: 0.5 + 0.13 * ((i * 5) % 3), style: STYLES[(i * 5 + 2) % STYLES.length],
  };
}

const ARM = /_(arm|elbow|hand)/, HANDS = /_hand/, LEG = /_(leg|knee|foot|toe)/, FOOT = /_(foot|toe)/, HEAD = /^(head|neck|left_eye|right_eye)$/;

/**
 * One body's drawn surface at rest: its vertices smoothed and pushed out where clothes are, so
 * that no anatomy shows, and the signed distances that say which garment each point is in.
 */
export function dress(body: Skeleton, raw: Float32Array, o: Outfit): THREE.BufferGeometry {
  const { index, bones, weights, flags, neighbours } = topo();
  const n = raw.length / 3;
  const at = (name: string) => body.at[body.index[name]];
  const position = raw.slice();
  const mask = new Float32Array(n * 4), extra = new Float32Array(n * 4);
  const thickness = new Float32Array(n), soften = new Float32Array(n), rounds = new Uint8Array(n);
  const neck = at("neck"), hips = at("hips");
  const eyes = [at("right_eye"), at("left_eye")];
  const eyeMid = eyes[0].clone().add(eyes[1]).multiplyScalar(0.5);
  const v = new THREE.Vector3();
  const share = (i: number, pattern: RegExp) => {
    let sum = 0;
    for (let k = 0; k < 4; k++) if (pattern.test(RIG.names[bones[i * 4 + k]])) sum += weights[i * 4 + k] / 255;
    return sum;
  };
  const parts = Array.from({ length: n }, (_, i) => ({
    arm: share(i, ARM), hand: share(i, HANDS), head: share(i, HEAD), leg: share(i, LEG), foot: share(i, FOOT),
    side: raw[i * 3] >= 0 ? "right" as const : "left" as const,
  }));
  /** Fills in the signed distances of vertex `i` when it is at `v`: positive is inside a garment. */
  const measure = (i: number) => {
    const { arm, hand, head, leg, foot, side } = parts[i];
    // Past the cuff is skin: measured along the forearm, a little short of the wrist.
    let cuff = 1;
    if (arm > 0.35) {
      const elbow = at(`${side}_elbow`), wrist = at(`${side}_hand`);
      const along = wrist.clone().sub(elbow).normalize();
      cuff = wrist.clone().sub(v).dot(along) - 0.012;
      if (hand > 0.6) cuff = Math.min(cuff, -0.004);
    }
    let collar = 1;
    if (arm < 0.5 && v.y > neck.y - 0.14) {
      const out = Math.hypot(v.x - neck.x, v.z - neck.z);
      const front = clamp((neck.z - v.z) / 0.06);
      collar = neck.y + 0.036 - 0.034 * front + 0.75 * Math.max(0, out - 0.058) - v.y;
      if (head > 0.75 && v.y > neck.y + 0.06) collar = Math.min(collar, -0.01);
    }
    const waist = arm > 0.35 ? 1 : v.y - (hips.y + 0.045);
    const ankle = foot + leg > 0.3 && v.y < 0.3 ? v.y - (at(`${side}_foot`).y + 0.012) : 1;
    mask.set([cuff, collar, waist, ankle], i * 4);
    return { cuff, collar, waist, ankle };
  };
  for (let i = 0; i < n; i++) {
    v.fromArray(raw, i * 3);
    const { arm, head } = parts[i];
    const { cuff, collar, waist, ankle } = measure(i);
    let hair = -1;
    if (head > 0.6 && collar < 0) {
      const dy = v.y - eyeMid.y, dz = v.z - eyeMid.z;
      hair = dy - (o.line - o.drop * Math.max(0, dz - 0.028) - 3.2 * (v.x - eyeMid.x) ** 2);
      // the ears stay clear
      if (Math.abs(v.x - eyeMid.x) > 0.062 && dz > 0.05 && dz < 0.12 && dy < 0.028) hair = Math.min(hair, -0.004);
    }
    // the second number is the height above the sole on a shoe
    extra.set([hair, v.y - 0.011, flags[i] & 2 ? 1 : 0, flags[i] & 1 && head > 0.6 ? 1 : 0], i * 4);

    if (cuff < 0 || collar < 0) {
      if (hair > 0 && o.style !== "bald") {
        const high = ramp(v.y - eyeMid.y - 0.04, 0.07);
        const depth = o.style === "full" ? 0.009 + 0.02 * high : o.style === "curly" ? 0.016
          : o.style === "bob" ? 0.012 : o.style === "bun" ? 0.007 : 0.004;
        thickness[i] = depth * ramp(hair, 0.022);
        soften[i] = 0.4; rounds[i] = 3;
      } else if (parts[i].hand > 0.5) { soften[i] = 0.3; rounds[i] = 2; }
      continue;
    }
    const covered = Math.min(ramp(cuff, 0.03), ramp(collar, 0.02));
    if (ankle < 0) { thickness[i] = 0.019; soften[i] = 0.75; rounds[i] = 14; }
    else if (arm > 0.35) { thickness[i] = 0.004 + 0.008 * covered; soften[i] = 0.5; rounds[i] = 5; }
    else if (waist < 0) {
      // trousers hang straighter below the knee
      const low = ramp(at("right_knee").y - v.y, 0.12);
      thickness[i] = 0.012 + 0.008 * low * ramp(ankle, 0.02);
      soften[i] = 0.8; rounds[i] = 14;
    } else {
      thickness[i] = (0.014 + 0.004 * (1 - ramp(waist, 0.04))) * covered;
      soften[i] = 0.8; rounds[i] = 16;
    }
  }
  // Smoothing takes the anatomy out of the clothed parts.
  const next = position.slice();
  for (let round = 0; round < 16; round++) {
    for (let i = 0; i < n; i++) {
      if (round >= rounds[i]) continue;
      const around = neighbours[i];
      for (let axis = 0; axis < 3; axis++) {
        let sum = 0;
        for (const j of around) sum += position[j * 3 + axis];
        const here = position[i * 3 + axis];
        next[i * 3 + axis] = here + soften[i] * (sum / around.length - here);
      }
    }
    position.set(next);
  }
  // Hems and collars are cut on the surface as drawn, so that their edges run straight.
  for (let i = 0; i < n; i++) {
    v.fromArray(position, i * 3);
    measure(i);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setIndex(new THREE.BufferAttribute(index, 1));
  const points = new THREE.BufferAttribute(position, 3);
  geometry.setAttribute("position", points);
  geometry.computeVertexNormals();
  const normals = geometry.getAttribute("normal");
  for (let i = 0; i < n; i++) {
    const t = thickness[i];
    points.setXYZ(i, points.getX(i) + normals.getX(i) * t,
      // soles are flat on the floor
      Math.max(points.getY(i) + normals.getY(i) * t, -0.002),
      points.getZ(i) + normals.getZ(i) * t);
  }
  geometry.computeVertexNormals();
  geometry.setAttribute("skinIndex", new THREE.Uint16BufferAttribute(Uint16Array.from(bones), 4));
  geometry.setAttribute("skinWeight", new THREE.Float32BufferAttribute(Float32Array.from(weights, (w) => w / 255), 4));
  geometry.setAttribute("mask", new THREE.BufferAttribute(mask, 4));
  geometry.setAttribute("extra", new THREE.BufferAttribute(extra, 4));
  return geometry;
}

// --- How a person is coloured ---

export type Look = "own" | "managed" | "unsure" | "reach" | "none";
type Colours = [number, number, number];
const STATE_COLOURS: Record<"managed" | "reach", Colours> = {
  managed: [0x2457dc, 0x18348c, 0x101f55], reach: [0xc92f4c, 0x87203a, 0x4a1522],
};
const PLASTER = 0xe4e2de; // a warm off-white

function uniforms(o: Outfit, body: Skeleton) {
  const colour = (hex: number) => ({ value: new THREE.Color(hex) });
  return {
    uHairLine: { value: new THREE.Vector2(o.line, o.drop) }, uHairOn: { value: o.style === "bald" ? 0 : 1 },
    uEyeR: { value: body.at[body.index.right_eye] }, uEyeL: { value: body.at[body.index.left_eye] },
    uTop: colour(o.top), uTrousers: colour(o.trousers), uShoes: colour(o.shoes), uSkin: colour(o.skin),
    uHair: colour(o.hair), uPale: { value: 0 }, uGlow: { value: 0 }, uFill: { value: new THREE.Color(0xffffff) },
  };
}
type Uniforms = ReturnType<typeof uniforms>;

function paint(u: Uniforms): THREE.MeshStandardMaterial {
  // both sides, so that the openings of the nose show skin and not what is behind the head
  const material = new THREE.MeshStandardMaterial({ roughness: 0.82, metalness: 0, side: THREE.DoubleSide });
  material.envMapIntensity = 0.55;
  material.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, u);
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nattribute vec4 mask;\nattribute vec4 extra;\nvarying vec4 vMask;\nvarying vec4 vExtra;\nvarying vec3 vRest;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvMask = mask;\nvExtra = extra;\nvRest = position;");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>
        varying vec4 vMask; varying vec4 vExtra; varying vec3 vRest;
        uniform vec3 uEyeR, uEyeL; uniform vec2 uHairLine;
        uniform vec3 uTop, uTrousers, uShoes, uSkin, uHair, uFill; uniform float uPale, uGlow, uHairOn;
        float inside(float d) { float w = max(fwidth(d), 1e-5); return smoothstep(-w, w, d); }
        float trim(float d, float width) { return inside(d) * (1.0 - inside(d - width)); }
        float brow(vec3 eye, float side) {
          float x = (vRest.x - eye.x) * side, y = vRest.y - eye.y, nx = clamp(x, -0.017, 0.021);
          return 0.0033 - length(vec2(x - nx, y - (0.022 - 6.0 * (nx - 0.004) * (nx - 0.004))));
        }`)
      .replace("#include <color_fragment>", `#include <color_fragment>
        vec3 cloth = mix(uTrousers, uTop, inside(vMask.z));
        cloth = mix(uShoes * (0.45 + 0.55 * inside(vExtra.y)), cloth, inside(vMask.w));
        cloth *= 1.0 - 0.22 * trim(vMask.z, 0.014) - 0.16 * trim(vMask.x, 0.016) - 0.18 * trim(vMask.y, 0.012);
        vec3 skin = mix(uSkin, uSkin * vec3(0.86, 0.62, 0.62), clamp(vExtra.z, 0.0, 1.0) * 0.75);
        float covered = min(inside(vMask.x), inside(vMask.y));
        vec3 body = mix(skin, cloth, covered);
        float front = step(vRest.z, uEyeR.z + 0.012) * step(0.5, 1.0 - covered);
        body = mix(body, mix(uHair, skin, 0.5), inside(max(brow(uEyeR, 1.0), brow(uEyeL, -1.0))) * front);
        // a hairline that rises over the forehead, drops behind and leaves the ears clear
        vec3 from = vRest - (uEyeR + uEyeL) * 0.5;
        float hair = from.y - (uHairLine.x - uHairLine.y * max(0.0, from.z - 0.028) - 3.2 * from.x * from.x);
        if (abs(from.x) > 0.062 && from.z > 0.05 && from.z < 0.12) hair = min(hair, from.y - 0.028);
        float onHair = inside(hair) * (1.0 - covered) * step(-0.14, from.y) * uHairOn;
        body = mix(body, uHair, onHair);
        float eye = step(0.99, vExtra.w);
        vec3 look = normalize(vRest - (vRest.x >= 0.0 ? uEyeR : uEyeL));
        vec3 ball = mix(vec3(0.84, 0.80, 0.76), vec3(0.14, 0.075, 0.04), inside(-look.z - 0.90));
        ball = mix(ball, vec3(0.025, 0.018, 0.015), inside(-look.z - 0.975));
        ball = mix(ball, vec3(1.0), inside(dot(look, normalize(vec3(0.16, 0.2, -1.0))) - 0.992));
        body = mix(body, ball, eye);
        // unpainted plaster: one warm white, with hems and collars left as the only drawing
        float hems = 1.0 - 0.2 * trim(vMask.z, 0.014) - 0.14 * trim(vMask.x, 0.016) - 0.16 * trim(vMask.y, 0.012);
        float part = mix(1.0, mix(0.8, mix(0.9, 1.0, inside(vMask.z)), inside(vMask.w)), covered);
        float white = mix(part * mix(1.0, hems, covered), 0.82, onHair) * (1.0 - 0.3 * eye * inside(-look.z - 0.93));
        diffuseColor.rgb = mix(body, uFill * white, uPale);
        // eye sockets are lifted a little, so that no face looks hollow
        float socket = (1.0 - covered) * (1.0 - smoothstep(0.012, 0.034, min(distance(vRest, uEyeR), distance(vRest, uEyeL))));`)
      .replace("#include <emissivemap_fragment>", `#include <emissivemap_fragment>
        float rim = pow(max(1.0 - abs(dot(normalize(vViewPosition), normal)), 0.0), 2.4);
        totalEmissiveRadiance += diffuseColor.rgb * (0.05 + 0.6 * uGlow + 0.14 * socket + 0.16 * eye)
          + rim * (1.0 - uPale) * vec3(0.10, 0.08, 0.06);`);
  };
  material.customProgramCacheKey = () => "person";
  return material;
}

/** Proportions of a standing adult as a share of stature, for the stand-in figure. */
function standIn(stature: number): Skeleton {
  const places: Record<string, [number, number, number]> = {
    hips: [0, 0.54, 0], neck: [0, 0.83, 0], head: [0, 0.9, -0.01], right_eye: [0.017, 0.935, -0.06],
    shoulder: [0.009, 0.815, 0], arm: [0.103, 0.81, 0.008], elbow: [0.118, 0.645, 0.008], hand: [0.124, 0.497, -0.01],
    index_1: [0.124, 0.45, -0.025], middle_1: [0.124, 0.448, -0.01], pinky_1: [0.124, 0.452, 0.02],
    leg: [0.055, 0.52, 0], knee: [0.056, 0.28, 0], foot: [0.058, 0.046, 0.02],
  };
  const joints = RIG.names.flatMap((name) => {
    const side = name.startsWith("left_") ? -1 : 1;
    const short = name.replace(/^(right|left)_/, "");
    const key = short.replace(/^hand_/, "").replace(/_[234]$/, "_1");
    const at = places[short] ?? places[key] ?? (name.includes("eye") ? places.right_eye
      : name.includes("toe") ? places.foot : name.includes("hand") ? places.index_1 : places.hips);
    return [at[0] * stature * side, at[1] * stature, at[2] * stature];
  });
  return skeleton(RIG, joints);
}

/** The parts of a hair style that stand off the head, in the rest body's own coordinates. */
function hairShape(body: Skeleton, position: THREE.BufferAttribute, style: Hair): THREE.BufferGeometry | undefined {
  if (style !== "bob" && style !== "bun" && style !== "curly") return undefined;
  const eye = body.at[body.index.right_eye].clone().add(body.at[body.index.left_eye]).multiplyScalar(0.5);
  const low = new THREE.Vector3(Infinity, Infinity, Infinity), high = low.clone().negate();
  const p = new THREE.Vector3();
  for (let i = 0; i < position.count; i++) {
    p.fromBufferAttribute(position, i);
    // the skull above the ears
    if (p.y < eye.y + 0.035) continue;
    low.min(p);
    high.max(p);
  }
  const wide = (high.x - low.x) / 2, deep = (high.z - low.z) / 2, x = (high.x + low.x) / 2, z = (high.z + low.z) / 2;
  if (style === "bun") {
    return new THREE.SphereGeometry(wide * 0.6, 20, 14).scale(1, 0.85, 1).translate(x, high.y - 0.012, z + deep * 0.62);
  }
  if (style === "bob") {
    // one shell round the head: down to the chin at the sides and back, to a fringe over the face
    const top = high.y + 0.012, around = 48, down = 16;
    const points: number[] = [], index: number[] = [];
    for (let j = 0; j <= down; j++) {
      for (let i = 0; i <= around; i++) {
        const turn = (i / around) * Math.PI * 2 - Math.PI; // 0 is the face, which is -z
        const face = 1 - THREE.MathUtils.smoothstep(Math.abs(turn), 0.75, 1.35);
        const end = THREE.MathUtils.lerp(eye.y - 0.1, eye.y + 0.05, face);
        const y = THREE.MathUtils.lerp(top, end, j / down);
        const up = clamp((y - eye.y) / (top - eye.y));
        const out = Math.pow(1 - Math.pow(up, 2.4), 0.5) * (1 - 0.14 * clamp((eye.y - 0.03 - y) / 0.07));
        points.push(x + Math.sin(turn) * out * wide * 1.11, y, z - Math.cos(turn) * out * deep * 1.12);
        if (j < down && i < around) {
          const at = j * (around + 1) + i, below = at + around + 1;
          index.push(at, below, at + 1, at + 1, below, below + 1);
        }
      }
    }
    const shell = new THREE.BufferGeometry();
    shell.setAttribute("position", new THREE.Float32BufferAttribute(points, 3));
    shell.setIndex(index);
    shell.computeVertexNormals();
    return shell;
  }
  const curls: THREE.BufferGeometry[] = [];
  for (let i = 0; i < 170; i++) {
    // evenly round the head (golden angle), leaving the face and neck clear
    const up = 1 - (i + 0.5) / 140, round = i * 2.39996, ring = Math.sqrt(Math.max(0, 1 - up * up));
    const at = new THREE.Vector3(Math.cos(round) * ring * wide * 1.08, up * 0.09, Math.sin(round) * ring * deep * 1.05);
    if (at.y < -0.012 || (at.z < -0.35 * deep && at.y < 0.045)) continue;
    const size = 0.016 + 0.006 * Math.abs(Math.sin(i * 12.9));
    curls.push(new THREE.IcosahedronGeometry(size, 1).translate(x + at.x, eye.y + 0.042 + at.y, z + at.z));
  }
  return mergeGeometries(curls);
}

const CAPSULE = new THREE.CapsuleGeometry(1, 1, 5, 14);

export class Person {
  readonly group = new THREE.Group();
  readonly body: Skeleton;
  readonly real: boolean;
  private u: Uniforms;
  private materials: THREE.MeshStandardMaterial[] = [];
  private bones: THREE.Bone[] = [];
  private skin?: () => void;
  private hair?: THREE.Mesh<THREE.BufferGeometry, THREE.MeshStandardMaterial>;
  private limbs: THREE.Mesh[] = [];
  private outfit: Outfit;
  solved?: Solved;
  points?: Points;

  constructor(order: number, readonly stature: number, data?: { positions: string; joints: string; step: number }) {
    this.outfit = outfit(order);
    this.real = Boolean(data);
    this.body = data ? skeleton(RIG, metres(data.joints, data.step)) : standIn(stature);
    this.u = uniforms(this.outfit, this.body);
    if (!data) return;
    const geometry = dress(this.body, metres(data.positions, data.step), this.outfit);
    const material = paint(this.u);
    this.materials.push(material);
    this.bones = RIG.names.map(() => {
      const bone = new THREE.Bone();
      bone.matrixAutoUpdate = false;
      bone.matrixWorldAutoUpdate = false;
      return bone;
    });
    const rig = new THREE.Skeleton(this.bones, this.body.at.map((p) => new THREE.Matrix4().makeTranslation(-p.x, -p.y, -p.z)));
    // The bones change only when the figure is posed, so a still crowd costs nothing to redraw.
    this.skin = rig.update.bind(rig);
    rig.update = () => {};
    const mesh = new THREE.SkinnedMesh(geometry, material);
    mesh.bind(rig, new THREE.Matrix4());
    mesh.boundingSphere = new THREE.Sphere();
    mesh.boundingBox = new THREE.Box3();
    mesh.castShadow = mesh.receiveShadow = true;
    this.group.add(mesh);
    const hair = hairShape(this.body, geometry.getAttribute("position") as THREE.BufferAttribute, this.outfit.style);
    if (!hair) return;
    this.hair = new THREE.Mesh(hair, new THREE.MeshStandardMaterial({
      color: this.outfit.hair, roughness: 0.85, side: THREE.DoubleSide,
    }));
    this.hair.material.envMapIntensity = 0.55;
    this.hair.matrixAutoUpdate = false;
    this.hair.castShadow = this.hair.receiveShadow = true;
    this.group.add(this.hair);
  }

  /** Stands the figure on these points. */
  pose(points: Points, extras: Extras = {}): void {
    this.points = points;
    this.solved = solve(this.body, points, extras);
    if (this.real) {
      const { q, p } = this.solved, one = new THREE.Vector3(1, 1, 1);
      this.bones.forEach((bone, i) => {
        // bone.matrixWorld carries the rest joint to where it is now
        bone.matrixWorld.compose(p[i], q[i], one);
      });
      this.skin!();
      const mesh = this.group.children[0] as THREE.SkinnedMesh;
      mesh.boundingSphere!.center.copy(p[this.body.index.spine_2]);
      mesh.boundingSphere!.radius = 1.35;
      if (this.hair) {
        const head = this.body.index.head, rest = this.body.at[head];
        this.hair.matrix.compose(p[head], q[head], one)
          .multiply(new THREE.Matrix4().makeTranslation(-rest.x, -rest.y, -rest.z));
        this.hair.matrixWorldNeedsUpdate = true;
      }
    } else this.capsules();
  }

  /** Where the drawn hand holds things: the number the retargeting is judged by. */
  hand(side: "right" | "left"): THREE.Vector3 | undefined {
    return this.solved && carried(this.body, this.solved, `${side}_hand`, gripRest(this.body, side));
  }

  top(): THREE.Vector3 {
    const head = this.solved?.p[this.body.index.head] ?? new THREE.Vector3();
    return head.clone().add(new THREE.Vector3(0, 0.22, 0));
  }

  /** Where a name goes: over the head, and over a hand that is raised higher than that. */
  tag(): THREE.Vector3 {
    const at = this.top();
    at.y = Math.max(at.y, ...(["r_hand", "l_hand"] as const).map((hand) => (this.points?.[hand]?.[1] ?? 0) + 0.17));
    return at;
  }

  /** Colours the figure as its own clothes moving `mix` of the way to a result. A result the
   *  computer could not give turns the whole figure to unpainted plaster. */
  look(look: Look, mix: number, glow = 0): void {
    const o = this.outfit, t = look === "own" ? 0 : clamp(mix);
    const plaster = look === "unsure" || look === "none";
    const to = look === "own" || plaster ? [o.top, o.trousers, o.shoes] : STATE_COLOURS[look];
    const other = new THREE.Color();
    const blend = (uniform: { value: THREE.Color }, from: number, into: number) =>
      uniform.value.set(from).lerp(other.set(into), t);
    blend(this.u.uTop, o.top, to[0]);
    blend(this.u.uTrousers, o.trousers, to[1]);
    blend(this.u.uShoes, o.shoes, to[2]);
    // plaster has no colour of its own to brighten, so being pointed out turns it warm yellow
    const fill = this.u.uFill.value.set(PLASTER).lerp(other.set(0xffc62e), Math.min(glow * 1.4, 1));
    this.u.uPale.value = plaster ? t : 0;
    this.u.uGlow.value = glow;
    this.hair?.material.color.set(o.hair).lerp(other.copy(fill).multiplyScalar(0.82), this.u.uPale.value);
    if (this.hair) this.hair.material.emissive.copy(this.hair.material.color).multiplyScalar(0.05 + 0.6 * glow);
    if (!this.real) this.tint();
  }

  // --- The stand-in figure: capsules on the same points, dressed by part ---

  private tint(): void {
    const u = this.u as unknown as Record<string, { value: THREE.Color }>;
    const pale = this.u.uPale.value;
    for (const limb of this.limbs) {
      const material = limb.material as THREE.MeshStandardMaterial;
      const paint = limb.userData.paint as string;
      const shade = paint === "uShoes" ? 0.8 : paint === "uTrousers" ? 0.9 : paint === "uHair" ? 0.82 : 1;
      material.color.copy(u[paint].value).lerp(this.u.uFill.value.clone().multiplyScalar(shade), pale);
      material.emissive.copy(material.color).multiplyScalar(0.05 + 0.6 * this.u.uGlow.value);
    }
  }

  private capsules(): void {
    const s = this.stature / 1.75, points = this.points!;
    const at = (name: string) => new THREE.Vector3(...points[name]);
    const right = at("r_shoulder").sub(at("l_shoulder")).normalize();
    const forward = new THREE.Vector3(0, 1, 0).cross(right).normalize();
    const chest = at("r_shoulder").add(at("l_shoulder")).multiplyScalar(0.5);
    const spine = chest.clone().sub(at("pelvis")).normalize();
    let used = 0;
    const limb = (name: string, a: THREE.Vector3, b: THREE.Vector3, radius: number, flat = 1) => {
      let mesh = this.limbs[used++];
      if (!mesh) {
        mesh = new THREE.Mesh(CAPSULE, new THREE.MeshStandardMaterial({ roughness: 0.85 }));
        mesh.userData.paint = name;
        mesh.castShadow = mesh.receiveShadow = true;
        this.group.add(mesh);
        this.limbs.push(mesh);
      }
      const length = a.distanceTo(b);
      const along = length > 1e-5 ? b.clone().sub(a).divideScalar(length) : new THREE.Vector3(0, 1, 0);
      const side = right.clone().addScaledVector(along, -right.dot(along));
      if (side.lengthSq() < 1e-4) side.copy(forward).addScaledVector(along, -forward.dot(along));
      side.normalize();
      mesh.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(side, along, side.clone().cross(along)));
      mesh.position.copy(a).add(b).multiplyScalar(0.5);
      // one unit capsule for every limb: its ends stretch with its length
      mesh.scale.set(radius, (length + 2 * radius) / 3, radius * flat);
    };
    limb("uTop", at("pelvis").addScaledVector(spine, 0.1 * s), chest.clone().addScaledVector(spine, -0.04 * s), 0.14 * s, 0.68);
    limb("uTrousers", at("pelvis").addScaledVector(right, -0.07 * s), at("pelvis").addScaledVector(right, 0.07 * s), 0.11 * s, 0.85);
    limb("uTop", at("l_shoulder").addScaledVector(right, 0.02), at("r_shoulder").addScaledVector(right, -0.02), 0.07 * s);
    const crown = at("pelvis").addScaledVector(spine, this.stature - points.pelvis[1] - 0.12 * s + (points.pelvis[1] - this.body.at[this.body.index.hips].y));
    limb("uSkin", chest, crown, 0.045 * s);
    limb("uSkin", crown, crown, 0.108 * s);
    const cap = crown.clone().addScaledVector(spine, 0.03 * s).addScaledVector(forward, -0.018 * s);
    if (this.outfit.style !== "bald") limb("uHair", cap, cap, 0.108 * s);
    for (const [side, sign] of [["r", 1], ["l", -1]] as const) {
      const hip = at("pelvis").addScaledVector(right, sign * 0.085 * s);
      const ankle = at(`${side}_foot`);
      limb("uTrousers", hip, ankle, 0.078 * s);
      const heel = ankle.clone().setY(ankle.y - 0.035);
      limb("uShoes", heel, heel.clone().addScaledVector(forward, 0.13 * s), 0.058 * s);
      limb("uTop", at(`${side}_shoulder`), at(`${side}_elbow`), 0.055 * s);
      limb("uTop", at(`${side}_elbow`), at(`${side}_wrist`), 0.044 * s);
      limb("uSkin", at(`${side}_wrist`), at(`${side}_wrist`).lerp(at(`${side}_hand`), 1 - PALM_DEPTH_M * 8), 0.03 * s);
    }
    this.tint();
  }
}
