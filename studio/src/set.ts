// The set: the stored kitchen given materials, a stage round it, light and a few decorations.
// Stored shapes keep their places and sizes; what is added here touches nothing a body uses.
import * as THREE from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";
import { toCreasedNormals } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import type { Design1 as Design } from "./bundle";
import { geometry, vec } from "./view";

type Node = Design["scene"][number];
export const FLOOR_DROP = 0.05; // the stage sits under the stored floor's slab
export const BACKDROP = 0xf3e2c4;

export function boundsOf(node: Node): THREE.Box3 {
  const shape = geometry(node);
  shape.geometry.computeBoundingBox();
  const box = shape.geometry.boundingBox!.clone().translate(shape.position);
  shape.geometry.dispose();
  return box;
}

/** A stored mesh that is a set of upright boxes, as those boxes, so their edges can be softened. */
export function boxes(node: Node): THREE.Box3[] | null {
  if (node.kind === "box") return [new THREE.Box3(vec(node.min), vec(node.max))];
  if (node.kind !== "mesh" || node.vertices.length % 8) return null;
  const out: THREE.Box3[] = [];
  for (let i = 0; i < node.vertices.length; i += 8) {
    const corners = node.vertices.slice(i, i + 8) as [number, number, number][];
    if ([0, 1, 2].some((axis) => new Set(corners.map((c) => c[axis])).size !== 2)) return null;
    out.push(new THREE.Box3().setFromPoints(corners.map(vec)));
  }
  return out;
}

// --- Painted textures. Seeded, so that every visit draws the same set. ---

function random(seed: number) {
  return () => (seed = (seed * 16807) % 2147483647) / 2147483647;
}

function canvas(width: number, height: number, draw: (g: CanvasRenderingContext2D, r: () => number) => void, seed = 7) {
  const element = document.createElement("canvas");
  [element.width, element.height] = [width, height];
  draw(element.getContext("2d")!, random(seed));
  return element;
}

function texture(source: HTMLCanvasElement, colour = true, repeat?: [number, number]): THREE.CanvasTexture {
  const map = new THREE.CanvasTexture(source);
  if (colour) map.colorSpace = THREE.SRGBColorSpace;
  map.anisotropy = 8;
  if (repeat) {
    map.wrapS = map.wrapT = THREE.RepeatWrapping;
    map.repeat.set(...repeat);
  }
  return map;
}

/** Soft blotches of light and dark over a flat colour. */
function mottle(g: CanvasRenderingContext2D, r: () => number, count: number, size: number, alpha: number) {
  const { width, height } = g.canvas;
  for (let i = 0; i < count; i++) {
    const x = r() * width, y = r() * height, radius = size * (0.3 + r());
    const tone = r() < 0.5 ? "0,0,0" : "255,255,255";
    const fade = g.createRadialGradient(x, y, 0, x, y, radius);
    fade.addColorStop(0, `rgba(${tone},${alpha})`);
    fade.addColorStop(1, `rgba(${tone},0)`);
    g.fillStyle = fade;
    g.fillRect(x - radius, y - radius, radius * 2, radius * 2);
  }
}

const flat = (colour: string, size = 512, seed = 3, strength = 1) => canvas(size, size, (g, r) => {
  g.fillStyle = colour;
  g.fillRect(0, 0, size, size);
  mottle(g, r, 90, size / 8, 0.035 * strength);
  mottle(g, r, 2600, size / 170, 0.07 * strength);
}, seed);

function grain(base: string, seed: number, planks = 0) {
  return canvas(1024, 512, (g, r) => {
    g.fillStyle = base;
    g.fillRect(0, 0, 1024, 512);
    const rows = planks || 1;
    for (let row = 0; row < rows; row++) {
      const top = (row * 512) / rows, tall = 512 / rows;
      const joint = r() * 1024;
      if (planks) {
        g.fillStyle = `rgba(${r() < 0.5 ? "90,55,20" : "255,235,200"},${0.04 + 0.1 * r()})`;
        g.fillRect(0, top, 1024, tall);
      }
      for (let line = 0; line < (planks ? 26 : 150); line++) {
        const y = top + r() * tall, wave = 2 + r() * 7, phase = r() * 7;
        g.strokeStyle = `rgba(${r() < 0.7 ? "110,66,24" : "255,232,190"},${0.06 + r() * 0.17})`;
        g.lineWidth = 0.6 + r() * 2.2;
        g.beginPath();
        for (let x = 0; x <= 1024; x += 32) g.lineTo(x, y + Math.sin(x / (90 + phase * 30) + phase) * wave * 0.5);
        g.stroke();
      }
      if (planks) {
        g.fillStyle = "rgba(70,40,15,0.4)";
        g.fillRect(0, top, 1024, 2.5);
        g.fillRect(joint, top, 2.5, tall);
        g.fillRect((joint + 512) % 1024, top, 2.5, tall);
      }
    }
    mottle(g, r, 40, 70, 0.04);
  }, seed);
}

const oak = (seed: number, tone = "#c99560") => texture(grain(tone, seed));

function standard(options: THREE.MeshStandardMaterialParameters, env = 0.6): THREE.MeshStandardMaterial {
  const material = new THREE.MeshStandardMaterial(options);
  material.envMapIntensity = env;
  return material;
}

export function materials() {
  const plasterMap = texture(flat("#f9bd34", 1024, 11, 0.8), true, [3, 2]);
  const plasterBump = texture(flat("#808080", 1024, 12, 3.2), false, [3, 2]);
  const steel = canvas(512, 512, (g, r) => {
    g.fillStyle = "#777";
    g.fillRect(0, 0, 512, 512);
    for (let i = 0; i < 2400; i++) {
      g.fillStyle = `rgba(${r() < 0.5 ? "0,0,0" : "255,255,255"},${0.04 + r() * 0.1})`;
      g.fillRect(r() * 512 - 80, r() * 512, 60 + r() * 260, 1);
    }
  }, 5);
  return {
    plaster: standard({ map: plasterMap, bumpMap: plasterBump, bumpScale: 0.9, roughness: 0.95 }, 0.35),
    cut: standard({ map: texture(flat("#f6ecd9"), true), roughness: 0.9 }, 0.4),
    plank: standard({ map: texture(grain("#dcb98c", 21, 9), true, [2, 1.8]), roughness: 0.62 }, 0.4),
    sage: standard({ map: texture(flat("#6f9283", 512, 4, 0.45)), roughness: 0.48 }),
    sageDark: standard({ color: 0x40584f, roughness: 0.7 }),
    cream: standard({ map: texture(flat("#f7f1e4", 512, 6, 0.3)), roughness: 0.5 }),
    creamDeep: standard({ map: texture(flat("#e9dcc4", 512, 8, 0.4)), roughness: 0.75 }, 0.3),
    oak: standard({ map: oak(31), roughness: 0.48 }),
    oakPale: standard({ map: oak(33, "#d6a873"), roughness: 0.5 }),
    steel: standard({ color: 0xc7c9cb, metalness: 0.85, roughness: 0.42, roughnessMap: texture(steel, false) }, 1),
    chrome: standard({ color: 0xe6e8ea, metalness: 1, roughness: 0.2 }, 1.2),
    bronze: standard({ color: 0x5a4330, metalness: 0.9, roughness: 0.34 }, 1.1),
    ceramic: new THREE.MeshPhysicalMaterial({ color: 0xf4efe6, roughness: 0.18, clearcoat: 0.6, envMapIntensity: 0.8 }),
    glaze: new THREE.MeshPhysicalMaterial({
      color: 0xc4121f, roughness: 0.22, clearcoat: 1, clearcoatRoughness: 0.08, envMapIntensity: 1.1,
      emissive: 0x3a0004,
    }),
    glass: new THREE.MeshPhysicalMaterial({
      color: 0xcfe4e2, roughness: 0.04, metalness: 0, transparent: true, opacity: 0.16, depthWrite: false,
      envMapIntensity: 2.2,
    }),
    terracotta: standard({ map: texture(flat("#c46a43", 256, 9)), roughness: 0.82 }),
    soil: standard({ color: 0x4a3524, roughness: 1 }),
    leaf: standard({ color: 0x4f7a3c, roughness: 0.62, side: THREE.DoubleSide }),
    leafPale: standard({ color: 0x79994a, roughness: 0.62, side: THREE.DoubleSide }),
    lemon: standard({ color: 0xf4c928, roughness: 0.55 }),
    cork: standard({ color: 0xb98a5a, roughness: 0.9 }),
    ink: standard({ color: 0x2c3448, roughness: 0.5 }),
    lamp: standard({ color: 0x2f5d62, roughness: 0.34, metalness: 0.4 }),
    bulb: standard({ color: 0xfff1cf, emissive: 0xffd58a, emissiveIntensity: 3.2 }),
  };
}
export type Materials = ReturnType<typeof materials>;

function mesh(shape: THREE.BufferGeometry, material: THREE.Material, x = 0, y = 0, z = 0): THREE.Mesh {
  const out = new THREE.Mesh(shape, material);
  out.position.set(x, y, z);
  out.castShadow = out.receiveShadow = true;
  return out;
}

function soft(box: THREE.Box3, material: THREE.Material, bevel = 0.006): THREE.Mesh {
  const size = box.getSize(new THREE.Vector3()), at = box.getCenter(new THREE.Vector3());
  const radius = Math.min(bevel, Math.min(size.x, size.y, size.z) * 0.32);
  return mesh(new RoundedBoxGeometry(size.x, size.y, size.z, 3, radius), material, at.x, at.y, at.z);
}

/** A framed door with a glazed middle, inside the stored door's outline, so the cup still shows. */
function glazedDoor(box: THREE.Box3, m: Materials): THREE.Object3D[] {
  const rail = 0.066, { min, max } = box;
  const part = (x0: number, y0: number, x1: number, y1: number) =>
    soft(new THREE.Box3(new THREE.Vector3(x0, y0, min.z), new THREE.Vector3(x1, y1, max.z)), m.cream);
  const pane = mesh(new THREE.BoxGeometry(max.x - min.x - 2 * rail, max.y - min.y - 2 * rail, 0.004), m.glass,
    (min.x + max.x) / 2, (min.y + max.y) / 2, (min.z + max.z) / 2);
  pane.castShadow = false;
  return [part(min.x, min.y, min.x + rail, max.y), part(max.x - rail, min.y, max.x, max.y),
    part(min.x + rail, min.y, max.x - rail, min.y + rail), part(min.x + rail, max.y - rail, max.x - rail, max.y), pane];
}

/** One stored node, drawn. The aisle limit is a rule of the study, not a thing in the room. */
export function drawNode(node: Node, m: Materials): THREE.Object3D[] {
  if (node.role === "clearance") return [];
  const whole = boundsOf(node), middle = whole.getCenter(new THREE.Vector3());
  const parts = boxes(node);
  if (node.role === "wall") {
    const size = whole.getSize(new THREE.Vector3());
    const wall = mesh(new THREE.BoxGeometry(size.x, size.y, size.z),
      m.plaster, middle.x, middle.y, middle.z);
    wall.material = [m.cut, m.cut, m.cut, m.cut, m.plaster, m.cut];
    wall.castShadow = false;
    return [wall];
  }
  if (node.role === "door" && parts && whole.min.y > 1) return glazedDoor(whole, m);
  if (node.role === "cup") {
    const radius = (whole.max.x - whole.min.x) / 2, height = whole.max.y - whole.min.y;
    // a slightly waisted cup inside the stored cylinder, with a lip and an inside
    const profile = [[0, 0], [0.8, 0], [0.9, 0.06], [0.88, 0.5], [1, 0.97], [0.96, 1], [0.88, 0.97], [0.82, 0.2], [0, 0.18]]
      .map(([r, y]) => new THREE.Vector2(r * radius, y * height));
    return [mesh(new THREE.LatheGeometry(profile, 40), m.glaze, middle.x, whole.min.y, middle.z)];
  }
  const byRole: Record<string, THREE.Material> = {
    floor: m.plank, cabinet: m.cream, appliance: m.steel, door: m.steel, counter: m.oak,
    basin: m.ceramic, faucet: m.chrome, shelf: m.oakPale, handle: m.bronze, table: m.oakPale,
  };
  let material = byRole[node.role] ?? m.cream;
  const low = node.role === "cabinet" && whole.max.y < 1.1;
  if (low) material = m.sage;
  if (!parts) {
    const shape = geometry(node);
    const creased = toCreasedNormals(shape.geometry, Math.PI / 4);
    shape.geometry.dispose();
    const out = mesh(creased, material, shape.position.x, shape.position.y, shape.position.z);
    if (shape.quaternion) out.quaternion.copy(shape.quaternion);
    return [out];
  }
  const out: THREE.Object3D[] = [];
  parts.forEach((box) => {
    const size = box.getSize(new THREE.Vector3()), at = box.getCenter(new THREE.Vector3());
    let use = material;
    if (node.role === "cabinet" && !low) {
      // The near side is glazed, so the cup is never hidden behind it.
      if (size.x < 0.05 && at.x > middle.x + 0.1) {
        const pane = soft(box, m.glass);
        pane.castShadow = false;
        out.push(pane);
        for (const [y, z, h, d] of [[box.min.y + 0.009, at.z, 0.018, size.z], [box.max.y - 0.009, at.z, 0.018, size.z],
          [at.y, box.max.z - 0.009, size.y, 0.018], [at.y, box.min.z + 0.009, size.y, 0.018]]) {
          out.push(mesh(new THREE.BoxGeometry(size.x + 0.001, h, d), m.cream, at.x, y, z));
        }
        return;
      }
      if (size.z < 0.05) use = m.creamDeep;
    }
    if (low && size.y < 0.12 && box.min.y < 0.01) use = m.sageDark;
    out.push(soft(box, use, node.role === "floor" ? 0.012 : node.role === "counter" ? 0.008 : 0.005));
  });
  if (node.role === "door") {
    // the appliance front: a dark control strip, flush enough to change nothing
    const size = whole.getSize(new THREE.Vector3());
    out.push(mesh(new THREE.BoxGeometry(size.x - 0.06, 0.05, 0.002), m.ink, middle.x, whole.max.y - 0.06, whole.max.z + 0.001));
    out.push(mesh(new THREE.BoxGeometry(size.x - 0.2, 0.018, 0.002), m.chrome, middle.x, whole.max.y - 0.135, whole.max.z + 0.001));
  }
  return out;
}

// --- Decorations ---

function leafShape(length: number, width: number): THREE.BufferGeometry {
  const shape = new THREE.PlaneGeometry(1, 1, 8, 16);
  const p = shape.getAttribute("position");
  for (let i = 0; i < p.count; i++) {
    const across = p.getX(i) * 2, t = p.getY(i) + 0.5;
    // a stalk, a broad middle and a pointed tip
    const half = (width / 2) * Math.pow(Math.sin(Math.PI * Math.min(Math.pow(t, 0.8) * 0.97 + 0.015, 1)), 0.9);
    const x = across * half;
    p.setXYZ(i, x, t * length - t * t * t * length * 0.16, Math.abs(x) * 0.42 + t * t * length * 0.3);
  }
  shape.computeVertexNormals();
  return shape;
}

function plant(m: Materials, at: THREE.Vector3, pot: number, leaves: number, length: number, seed: number) {
  const group = new THREE.Group();
  group.position.copy(at);
  const r = random(seed);
  group.add(mesh(new THREE.CylinderGeometry(pot, pot * 0.72, pot * 1.7, 28), m.terracotta, 0, pot * 0.85, 0));
  group.add(mesh(new THREE.TorusGeometry(pot, pot * 0.08, 10, 36).rotateX(Math.PI / 2), m.terracotta, 0, pot * 1.68, 0));
  group.add(mesh(new THREE.CircleGeometry(pot * 0.93, 28).rotateX(-Math.PI / 2), m.soil, 0, pot * 1.66, 0));
  for (let i = 0; i < leaves; i++) {
    const tall = length * (0.5 + 0.75 * r());
    const leaf = mesh(leafShape(tall, tall * (0.3 + 0.14 * r())), i % 3 ? m.leaf : m.leafPale, 0, pot * (1.6 + r() * 0.6), 0);
    leaf.rotation.set(0.08 + r() * 0.7, i * 2.39996 + r() * 0.3, 0, "YXZ");
    group.add(leaf);
  }
  return group;
}

function jar(m: Materials, x: number, y: number, z: number, radius: number, height: number, filled: THREE.Material) {
  const group = new THREE.Group();
  group.position.set(x, y, z);
  const glass = mesh(new THREE.CylinderGeometry(radius, radius, height, 24), m.glass, 0, height / 2, 0);
  glass.castShadow = false;
  group.add(mesh(new THREE.CylinderGeometry(radius * 0.86, radius * 0.86, height * 0.66, 20), filled, 0, height * 0.35, 0),
    glass, mesh(new THREE.CylinderGeometry(radius * 0.72, radius * 0.72, height * 0.14, 20), m.cork, 0, height * 1.07, 0));
  return group;
}

// What some decorations sit on, where the stored kitchen they were placed for has it.
const RESTS = {
  counter: { role: "counter", min: [-0.6, 0.86, 0], max: [0.6, 0.9, 0.6] },
  cupboard: { role: "cabinet", min: [-0.6, 0, 0], max: [0, 0.86, 0.58] },
  table: { role: "table", min: [0.9, 0, 0.75], max: [1.7, 0.75, 1.25] },
};

/** Shows the decorations that sit on something only where this design has it in that place. */
export function placeDecorations(decor: THREE.Group, design: Design): void {
  for (const group of decor.children) {
    const rest = RESTS[group.name as keyof typeof RESTS];
    if (!rest) continue;
    const there = new THREE.Box3(vec(rest.min as [number, number, number]), vec(rest.max as [number, number, number]));
    group.visible = design.scene.some((node) => {
      if (node.role !== rest.role) return false;
      const at = boundsOf(node);
      return at.min.distanceTo(there.min) < 0.01 && at.max.distanceTo(there.max) < 0.01;
    });
  }
}

export function decorations(m: Materials): THREE.Group {
  const out = new THREE.Group();
  const add = (...things: THREE.Object3D[]) => out.add(...things);
  const on = (name: keyof typeof RESTS) => {
    const group = new THREE.Group();
    group.name = name;
    out.add(group);
    return (...things: THREE.Object3D[]) => group.add(...things);
  };
  const counter = on("counter"), cupboard = on("cupboard"), table = on("table");
  const cylinder = (r1: number, r2: number, h: number, material: THREE.Material, x: number, y: number, z: number) =>
    mesh(new THREE.CylinderGeometry(r1, r2, h, 28), material, x, y, z);
  // two open shelves on the wall, left of the kitchen and clear of the open cabinet door
  const shelves = new THREE.Group();
  shelves.position.x = -0.2;
  add(shelves);
  for (const y of [1.42, 1.84]) shelves.add(soft(new THREE.Box3(new THREE.Vector3(-1.62, y - 0.028, 0), new THREE.Vector3(-0.88, y, 0.19)), m.oak));
  shelves.add(jar(m, -1.5, 1.42, 0.1, 0.055, 0.15, m.cork), jar(m, -1.36, 1.42, 0.1, 0.042, 0.11, m.lemon),
    jar(m, -1.25, 1.42, 0.09, 0.05, 0.19, m.creamDeep), plant(m, new THREE.Vector3(-1.02, 1.42, 0.1), 0.05, 9, 0.13, 17));
  shelves.add(jar(m, -1.04, 1.84, 0.1, 0.05, 0.13, m.terracotta), cylinder(0.075, 0.05, 0.08, m.sage, -1.45, 1.88, 0.1),
    cylinder(0.035, 0.05, 0.17, m.ceramic, -1.27, 1.925, 0.09));
  // floor plant in the corner
  add(plant(m, new THREE.Vector3(-1.78, 0, 0.3), 0.15, 34, 0.6, 41));
  // on the counter, to the right: a board against the tiles, a bowl of lemons, two jars
  counter(soft(new THREE.Box3(new THREE.Vector3(0.02, 0.9, 0.012), new THREE.Vector3(0.24, 1.2, 0.034)), m.oakPale, 0.01));
  counter(cylinder(0.105, 0.065, 0.065, m.ceramic, 0.3, 0.933, 0.3));
  for (const [x, y, z] of [[0.26, 0.985, 0.29], [0.34, 0.98, 0.32], [0.31, 0.985, 0.25], [0.3, 1.025, 0.29]]) {
    const lemon = mesh(new THREE.SphereGeometry(0.038, 18, 14), m.lemon, x, y, z);
    lemon.scale.set(1.2, 0.95, 0.95);
    counter(lemon);
  }
  counter(jar(m, 0.46, 0.9, 0.1, 0.05, 0.16, m.cork), jar(m, 0.54, 0.9, 0.2, 0.04, 0.11, m.terracotta));
  for (let i = 0; i < 4; i++) counter(cylinder(0.085, 0.07, 0.012, m.ceramic, -0.53, 0.906 + i * 0.013, 0.5));
  // inside the open cupboard under the counter
  cupboard(cylinder(0.12, 0.11, 0.17, m.terracotta, -0.42, 0.205, 0.3), cylinder(0.125, 0.125, 0.02, m.terracotta, -0.42, 0.3, 0.3));
  for (let i = 0; i < 3; i++) cupboard(cylinder(0.11 - i * 0.008, 0.06, 0.05, m.ceramic, -0.17, 0.145 + i * 0.038, 0.33));
  // a wall lamp over the table
  const arm = new THREE.CatmullRomCurve3([[1.66, 1.86, 0.01], [1.66, 2.08, 0.08], [1.66, 2.12, 0.26], [1.66, 2.0, 0.4]]
    .map(([x, y, z]) => new THREE.Vector3(x, y, z)));
  add(mesh(new THREE.TubeGeometry(arm, 40, 0.012, 10), m.lamp), cylinder(0.055, 0.055, 0.02, m.lamp, 1.66, 1.86, 0.012),
    mesh(new THREE.SphereGeometry(0.12, 32, 18, 0, Math.PI * 2, 0, Math.PI / 2), m.lamp, 1.66, 1.89, 0.4),
    mesh(new THREE.SphereGeometry(0.042, 18, 12), m.bulb, 1.66, 1.89, 0.4));
  (m.lamp as THREE.MeshStandardMaterial).side = THREE.DoubleSide;
  // a small vase on the table
  table(cylinder(0.035, 0.055, 0.16, m.ceramic, 1.52, 0.83, 0.92), plant(m, new THREE.Vector3(1.52, 0.88, 0.92), 0.018, 8, 0.2, 53),
    cylinder(0.11, 0.09, 0.015, m.ceramic, 1.14, 0.758, 1.06));
  return out;
}

/** The tiled strip behind the counter and the skirting along the foot of the wall. */
export function wallTrim(m: Materials): THREE.Group {
  const out = new THREE.Group();
  const tiles = canvas(1200, 500, (g, r) => {
    g.fillStyle = "#cdbfa6";
    g.fillRect(0, 0, 1200, 500);
    for (let y = 0; y < 500; y += 100) {
      for (let x = -((y / 100) % 2) * 100; x < 1200; x += 200) {
        const light = 236 + r() * 16;
        g.fillStyle = `rgb(${light},${light - 5},${light - 17})`;
        g.beginPath();
        g.roundRect(x + 4, y + 4, 192, 92, 9);
        g.fill();
      }
    }
    mottle(g, r, 300, 30, 0.035);
  }, 61);
  const height = canvas(1200, 500, (g) => {
    g.fillStyle = "#000";
    g.fillRect(0, 0, 1200, 500);
    g.filter = "blur(3px)";
    g.fillStyle = "#fff";
    for (let y = 0; y < 500; y += 100) {
      for (let x = -((y / 100) % 2) * 100; x < 1200; x += 200) g.fillRect(x + 7, y + 7, 186, 86);
    }
  });
  const strip = mesh(new THREE.PlaneGeometry(1.2, 0.5), standard({
    map: texture(tiles), bumpMap: texture(height, false), bumpScale: 3, roughness: 0.16,
  }, 0.9), 0, 1.15, 0.003);
  strip.castShadow = false;
  out.add(strip, soft(new THREE.Box3(new THREE.Vector3(-0.62, 1.385, 0), new THREE.Vector3(-0.3, 1.405, 0.03)), m.oak),
    soft(new THREE.Box3(new THREE.Vector3(0.3, 1.385, 0), new THREE.Vector3(0.62, 1.405, 0.03)), m.oak));
  for (const [a, b] of [[-2, -0.6], [0.6, 2]]) {
    out.add(soft(new THREE.Box3(new THREE.Vector3(a, 0, 0), new THREE.Vector3(b, 0.08, 0.016)), m.cream, 0.004));
  }
  return out;
}

// The return wall on the left and its window are illustration: the study stores one wall. It
// stands outside the stored floor, clear of everything a body uses or walks through.
const SIDE_X = -2.05, SIDE_END = 1.9, SIDE_TOP = 2.5;
const PANES = { z0: 0.35, z1: 1.65, y0: 0.98, y1: 2.22, columns: 3, rows: 2 };
const box = (x0: number, y0: number, z0: number, x1: number, y1: number, z1: number) =>
  new THREE.Box3(new THREE.Vector3(x0, y0, z0), new THREE.Vector3(x1, y1, z1));

/** The wall with its window. `clip` cuts it down, like a model's, where it would be in the way. */
export function sideWall(m: Materials, clip: THREE.Plane): THREE.Group {
  const out = new THREE.Group();
  const cut = (material: THREE.Material) => {
    const own = material.clone();
    own.clippingPlanes = [clip];
    own.clipShadows = true;
    return own;
  };
  const plaster = cut(m.plaster), cream = cut(m.cream), wood = cut(m.oak);
  const add = (bounds: THREE.Box3, material: THREE.Material) => {
    // plain boxes: beside one another, softened edges would leave seams
    const size = bounds.getSize(new THREE.Vector3()), at = bounds.getCenter(new THREE.Vector3());
    const part = mesh(new THREE.BoxGeometry(size.x, size.y, size.z), material, at.x, at.y, at.z);
    part.castShadow = false; // the sun's picture already carries this wall's shade
    out.add(part);
  };
  const { z0, z1, y0, y1, columns, rows } = PANES, back = SIDE_X - 0.1;
  add(box(back, -FLOOR_DROP, -0.1, SIDE_X, y0, SIDE_END), plaster);
  add(box(back, y1, -0.1, SIDE_X, SIDE_TOP, SIDE_END), plaster);
  add(box(back, y0, -0.1, SIDE_X, y1, z0), plaster);
  add(box(back, y0, z1, SIDE_X, y1, SIDE_END), plaster);
  // closes the corner with the stored wall and floor
  add(box(SIDE_X, -FLOOR_DROP, -0.1, -2, SIDE_TOP, 0), plaster);
  add(box(SIDE_X, -FLOOR_DROP, 0, -2, 0, SIDE_END), cut(m.plank));
  add(box(SIDE_X, 0, 0, SIDE_X + 0.016, 0.08, SIDE_END), cream);
  // frame, glazing bars and sill
  const bar = 0.035, rail = 0.06, x0 = SIDE_X - 0.05, x1 = SIDE_X + 0.018;
  add(box(x0, y0, z0, x1, y1, z0 + rail), cream);
  add(box(x0, y0, z1 - rail, x1, y1, z1), cream);
  add(box(x0, y1 - rail, z0, x1, y1, z1), cream);
  add(box(x0, y0, z0, x1, y0 + rail, z1), cream);
  for (let i = 1; i < columns; i++) {
    const z = z0 + ((z1 - z0) * i) / columns;
    add(box(x0, y0, z - bar / 2, SIDE_X - 0.02, y1, z + bar / 2), cream);
  }
  for (let j = 1; j < rows; j++) {
    const y = y0 + ((y1 - y0) * j) / rows;
    add(box(x0, y - bar / 2, z0, SIDE_X - 0.02, y + bar / 2, z1), cream);
  }
  add(box(SIDE_X - 0.04, y0 - 0.04, z0 - 0.06, SIDE_X + 0.11, y0, z1 + 0.06), wood);
  // the bright day outside
  const sky = texture(canvas(16, 256, (g) => {
    const day = g.createLinearGradient(0, 0, 0, 256);
    day.addColorStop(0, "#cfe6fb");
    day.addColorStop(0.6, "#fdf6e4");
    day.addColorStop(1, "#fff1cc");
    g.fillStyle = day;
    g.fillRect(0, 0, 16, 256);
  }));
  const glow = new THREE.MeshBasicMaterial({ map: sky, color: new THREE.Color(1.2, 1.2, 1.2), clippingPlanes: [clip], fog: false });
  const outside = new THREE.Mesh(new THREE.PlaneGeometry(z1 - z0, y1 - y0).rotateY(Math.PI / 2), glow);
  outside.position.set(SIDE_X - 0.06, (y0 + y1) / 2, (z0 + z1) / 2);
  out.add(outside);
  const pot = plant(m, new THREE.Vector3(SIDE_X + 0.05, y0, z0 + 0.22), 0.045, 9, 0.13, 29);
  pot.traverse((o) => {
    const part = o as THREE.Mesh;
    if (part.isMesh) { part.material = cut(part.material as THREE.Material); part.castShadow = false; }
  });
  out.add(pot);
  return out;
}

/** The big warm floor round the room, fading into the backdrop. */
export function stage(): THREE.Mesh {
  const fade = canvas(512, 512, (g) => {
    const round = g.createRadialGradient(256, 256, 0, 256, 256, 256);
    round.addColorStop(0, "#fff");
    round.addColorStop(0.42, "#fff");
    round.addColorStop(1, "#000");
    g.fillStyle = round;
    g.fillRect(0, 0, 512, 512);
  });
  const floor = mesh(new THREE.CircleGeometry(16, 96).rotateX(-Math.PI / 2), standard({
    color: 0xefdfc4, alphaMap: texture(fade, false),
    transparent: true, roughness: 0.93,
  }, 0.3), 0, -FLOOR_DROP, 2);
  floor.castShadow = false;
  floor.renderOrder = -1;
  return floor;
}

export function backdrop(): THREE.Texture {
  return texture(canvas(16, 512, (g) => {
    const sky = g.createLinearGradient(0, 0, 0, 512);
    sky.addColorStop(0, "#f9eeda");
    sky.addColorStop(0.55, "#f3e0bf");
    sky.addColorStop(1, "#e6cda3");
    g.fillStyle = sky;
    g.fillRect(0, 0, 16, 512);
  }));
}

/** A warm room to reflect: a soft sky, a warm floor and a bright window. */
export function environment(renderer: THREE.WebGLRenderer): THREE.Texture {
  const room = new THREE.Scene();
  const panel = (colour: number, strength: number, w: number, h: number, at: [number, number, number]) => {
    const material = new THREE.MeshBasicMaterial({ color: new THREE.Color(colour).multiplyScalar(strength), side: THREE.DoubleSide });
    const out = new THREE.Mesh(new THREE.PlaneGeometry(w, h), material);
    out.position.set(...at);
    out.lookAt(0, 0, 0);
    room.add(out);
  };
  room.add(new THREE.Mesh(new THREE.SphereGeometry(20, 24, 16),
    new THREE.MeshBasicMaterial({ color: new THREE.Color(0xe9d9bd).multiplyScalar(0.7), side: THREE.BackSide })));
  panel(0xfff4dd, 5, 6, 7, [-9, 6, 4]);
  panel(0xffffff, 1.8, 12, 5, [0, 10, 0]);
  panel(0xc9a170, 0.7, 20, 20, [0, -8, 0]);
  panel(0xcfe0ee, 1.6, 5, 6, [10, 2, 6]);
  const maker = new THREE.PMREMGenerator(renderer);
  const out = maker.fromScene(room, 0.03).texture;
  maker.dispose();
  return out;
}

/** The late-morning sun. It comes in from the left, and its picture carries the shade of the
 *  side wall and the light through its panes, so they fall where that window would put them. */
export function sun(): { light: THREE.SpotLight; target: THREE.Object3D } {
  const aim = new THREE.Vector3(0.1, 0.4, 2.2);
  const from = new THREE.Vector3(-0.66, 0.53, 0.53).normalize().multiplyScalar(16).add(aim);
  const angle = 0.46;
  const light = new THREE.SpotLight(0xffe2b4, 6.4, 0, angle, 0.5, 0);
  light.position.copy(from);
  const target = new THREE.Object3D();
  target.position.copy(aim);
  light.target = target;
  // Where a point of the room falls in the light's picture, so the panes land where they should.
  const forward = aim.clone().sub(from).normalize();
  const right = forward.clone().cross(new THREE.Vector3(0, 1, 0)).normalize();
  const up = right.clone().cross(forward);
  const seen = (p: THREE.Vector3): [number, number] => {
    const d = p.clone().sub(from);
    const scale = 1 / (d.dot(forward) * Math.tan(angle) * 2);
    return [(0.5 + d.dot(right) * scale) * 1024, (0.5 - d.dot(up) * scale) * 1024];
  };
  const cookie = canvas(1024, 1024, (g) => {
    g.fillStyle = "#7b7671";
    g.fillRect(0, 0, 1024, 1024);
    /** A rectangle in the side wall's plane, as the sun sees it. */
    const onWall = (z0: number, y0: number, z1: number, y1: number) => {
      g.beginPath();
      for (const [y, z] of [[y0, z0], [y0, z1], [y1, z1], [y1, z0]]) g.lineTo(...seen(new THREE.Vector3(SIDE_X, y, z)));
      g.fill();
    };
    g.filter = "blur(1.5px)";
    g.fillStyle = "#4c4948";
    onWall(-0.1, -FLOOR_DROP, SIDE_END, SIDE_TOP);
    g.fillStyle = "#ffffff";
    const { z0, z1, y0, y1, columns, rows } = PANES;
    const wide = (z1 - z0) / columns, tall = (y1 - y0) / rows, bar = 0.04;
    for (let i = 0; i < columns; i++) {
      for (let j = 0; j < rows; j++) {
        onWall(z0 + i * wide + bar, y0 + j * tall + bar, z0 + (i + 1) * wide - bar, y0 + (j + 1) * tall - bar);
      }
    }
  });
  light.map = texture(cookie);
  light.castShadow = true;
  light.shadow.camera.near = 6;
  light.shadow.camera.far = 30;
  light.shadow.bias = -0.00008;
  light.shadow.normalBias = 0.012;
  light.shadow.radius = 4;
  return { light, target };
}
