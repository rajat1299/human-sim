// Draws stored geometry. It never measures, intersects or decides anything.
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { CSS2DObject, CSS2DRenderer } from "three/examples/jsm/renderers/CSS2DRenderer.js";
import type { Attempt, Body, Design1 as Design, Frame } from "./bundle";

export type Preset = "cutaway" | "side" | "front" | "eye";
type Vec = [number, number, number];
type Matrix = NonNullable<Frame["transforms"]>[string];
type Node = Design["scene"][number];
type Boundary = { center: Vec; radius: number; normal: Vec; label: string };

export interface Drawing {
  design: Design;
  ghost?: { design: Design; frame?: Frame; attempt?: Attempt; boundaries: Boundary[] };
  body?: Body;
  attempt?: Attempt;
  frame?: Frame;
  lines: { start: Vec; end: Vec; color: number }[];
  boundaries: Boundary[];
  markers: { at: Vec; label: string }[];
  eye?: Vec; // where the eye view looks from
  sweep: Frame[]; // every stored pose of this trial, so framing keeps moving things in view
  highlight: Set<string>;
  showSurface: boolean;
  showForces: boolean;
  section: boolean;
}

export const COLORS: Record<string, number> = {
  counter: 0x8a7f70, shelf: 0xa0703c, screen: 0x7b4fb3, wrist_target: 0xd9480f,
  sight_mark: 0x0b7285, actor: 0x1d4ed8, goal: 0xc026d3, door: 0x9a6b2f, obstacle: 0x8a7f70,
  other: 0x7d879a, rig: 0x1d4ed8, ghost: 0x555b66,
  line: 0x16181d, sight: 0x0b7285, boundary: 0x1d4ed8, force: 0x0891b2,
};
export const METRES_PER_NEWTON = 0.005;

export const vec = (v: Vec) => new THREE.Vector3(...v);

export function geometry(node: Node): { geometry: THREE.BufferGeometry; position: THREE.Vector3; quaternion?: THREE.Quaternion } {
  if (node.kind === "box") {
    const min = vec(node.min), max = vec(node.max), size = max.clone().sub(min);
    return { geometry: new THREE.BoxGeometry(size.x, size.y, size.z), position: min.add(max).multiplyScalar(0.5) };
  }
  if (node.kind === "sphere") {
    return { geometry: new THREE.SphereGeometry(node.radius, 24, 16), position: vec(node.center) };
  }
  if (node.kind === "capsule") return capsule(node.start, node.end, node.radius);
  const buffer = new THREE.BufferGeometry();
  buffer.setAttribute("position", new THREE.Float32BufferAttribute(node.vertices.flat(), 3));
  buffer.setIndex(node.faces.flat());
  buffer.computeVertexNormals();
  return { geometry: buffer, position: new THREE.Vector3() };
}

function capsule(start: Vec, end: Vec, radius: number) {
  const a = vec(start), b = vec(end), axis = b.clone().sub(a);
  return {
    geometry: new THREE.CapsuleGeometry(radius, axis.length(), 6, 12),
    position: a.add(b).multiplyScalar(0.5),
    quaternion: new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), axis.normalize()),
  };
}

export class View {
  private scene = new THREE.Scene();
  private content = new THREE.Group();
  private rig = new THREE.Group();
  private main?: { renderer: THREE.WebGLRenderer; labels: CSS2DRenderer; camera: THREE.PerspectiveCamera; controls: OrbitControls };
  private plan?: { renderer: THREE.WebGLRenderer; camera: THREE.OrthographicCamera };
  private bounds = new THREE.Box3(); // the whole stored scene
  private focus = new THREE.Box3(); // around the body and targets
  private framed = false;
  private eye?: { from: Vec; to: Vec };
  private sectionX = 0;
  private section = false;
  preset: Preset = "cutaway";
  private started = false;

  constructor(private mainHost: HTMLElement, private planHost: HTMLElement) {
    this.scene.background = new THREE.Color(0xeef1f5);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x667085, 2.2), this.content, this.rig);
    const sun = new THREE.DirectionalLight(0xffffff, 1);
    sun.position.set(2, 4, 3);
    this.scene.add(sun);
  }

  get available(): boolean {
    return Boolean(this.main && this.plan);
  }

  /** Takes the WebGL contexts. Not before the views are on screen, so that none are wasted. */
  start(): void {
    if (this.started) return;
    this.started = true;
    const { mainHost, planHost } = this;
    try {
      const make = (host: HTMLElement) => {
        const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
        renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
        host.append(renderer.domElement);
        return renderer;
      };
      const renderer = make(mainHost);
      const camera = new THREE.PerspectiveCamera(35, 1, 0.01, 100);
      const labels = new CSS2DRenderer();
      Object.assign(labels.domElement.style, { position: "absolute", top: "0", left: "0", pointerEvents: "none" });
      mainHost.append(labels.domElement);
      const canvas = renderer.domElement;
      canvas.tabIndex = 0;
      canvas.setAttribute("role", "img");
      canvas.setAttribute("aria-label", "3D cutaway of the stored scene. The same information is in the evidence panel and the tables.");
      const controls = new OrbitControls(camera, canvas);
      controls.listenToKeyEvents(canvas);
      canvas.addEventListener("keydown", (event) => {
        const factor = event.key === "+" || event.key === "=" ? 0.85 : event.key === "-" ? 1.18 : 0;
        if (!factor) return;
        camera.position.sub(controls.target).multiplyScalar(factor).add(controls.target);
        controls.update();
        this.draw();
      });
      controls.addEventListener("change", () => this.draw());
      this.main = { renderer, labels, camera, controls };
      const planRenderer = make(planHost);
      planRenderer.domElement.setAttribute("role", "img");
      planRenderer.domElement.setAttribute("aria-label", "Plan view of the stored scene from above.");
      this.plan = { renderer: planRenderer, camera: new THREE.OrthographicCamera(-1, 1, 1, -1, 0.01, 100) };
      new ResizeObserver(() => this.draw()).observe(mainHost);
      new ResizeObserver(() => this.draw()).observe(planHost);
    } catch {
      for (const host of [mainHost, planHost]) {
        const note = document.createElement("p");
        note.className = "fallback";
        note.textContent = "3D view unavailable (WebGL did not start). The tables below hold the stored geometry.";
        host.replaceChildren(note);
      }
    }
  }

  update(drawing: Drawing): void {
    clear(this.content);
    clear(this.rig);
    const { design, body, attempt, frame } = drawing;

    for (const node of design.scene) this.addNode(node, frame, drawing.highlight.has(node.id));
    for (const node of drawing.ghost?.design.scene ?? []) {
      const shape = geometry(node);
      const group = moved(drawing.ghost!.frame?.transforms?.[node.id]);
      this.place(group, outline(shape.geometry, COLORS.ghost, true), shape);
      this.content.add(group);
      shape.geometry.dispose();
    }
    if (attempt && frame) this.addRig(this.rig, attempt, frame, COLORS.rig, 0.55, drawing.showSurface);
    if (drawing.ghost?.attempt && drawing.ghost.frame) {
      this.addRig(this.rig, drawing.ghost.attempt, drawing.ghost.frame, COLORS.ghost, 0.2, false);
    }
    for (const [name, point] of [["eye", body?.eye], ["shoulder", body?.shoulder]] as const) {
      if (!point) continue;
      const dot = solid(new THREE.SphereGeometry(0.022, 16, 12), COLORS.rig, 1);
      dot.position.copy(vec(point as Vec));
      this.rig.add(dot);
      this.label(this.rig, name, vec(point as Vec));
    }
    for (const line of drawing.lines) {
      this.content.add(polyline([vec(line.start), vec(line.end)], line.color, true));
    }
    for (const b of drawing.boundaries) this.addBoundary(b, COLORS.boundary);
    for (const b of drawing.ghost?.boundaries ?? []) this.addBoundary(b, COLORS.ghost);
    for (const marker of drawing.markers) {
      const dot = solid(new THREE.SphereGeometry(0.012, 12, 8), COLORS.line, 1);
      dot.position.copy(vec(marker.at));
      this.content.add(dot);
      this.label(this.content, marker.label, vec(marker.at).add(new THREE.Vector3(0, -0.05, 0)));
    }
    if (drawing.showForces) {
      for (const force of frame?.forces ?? []) {
        const newtons = vec(force.newtons), size = newtons.length();
        if (!size) continue;
        this.content.add(new THREE.ArrowHelper(newtons.normalize(), vec(force.at), size * METRES_PER_NEWTON, COLORS.force, 0.04, 0.025));
        this.label(this.content, `${force.label} ${size.toFixed(1)} N`, vec(force.at));
      }
    }

    this.section = drawing.section && Boolean(body?.shoulder);
    this.sectionX = body?.shoulder?.[0] ?? 0;
    const mark = design.scene.find((n) => n.role === "sight_mark");
    this.eye = drawing.eye && mark?.kind === "sphere" ? { from: drawing.eye, to: mark.center as Vec } : undefined;
    if (!this.framed && this.main) {
      this.bounds.setFromObject(this.content).union(new THREE.Box3().setFromObject(this.rig));
      for (const node of design.scene) {
        const shape = geometry(node);
        shape.geometry.computeBoundingBox();
        const rest = shape.geometry.boundingBox!.clone().translate(shape.position);
        for (const pose of drawing.sweep) {
          const matrix = pose.transforms?.[node.id];
          if (matrix) this.bounds.union(rest.clone().applyMatrix4(new THREE.Matrix4().set(...matrix)));
        }
        shape.geometry.dispose();
      }
      const points = [body?.eye, body?.shoulder, ...design.scene.map((n) => (n.kind === "sphere" ? n.center : null)),
        ...Object.values(frame?.joints ?? {}), ...drawing.lines.flatMap((l) => [l.start, l.end])]
        .filter(Boolean).map((p) => vec(p as Vec));
      // Without a body to centre on, show the whole stored scene.
      this.focus = body?.shoulder && points.length ? new THREE.Box3().setFromPoints(points).expandByScalar(0.3) : this.bounds.clone();
      for (const box of [this.bounds, this.focus]) {
        if (box.isEmpty()) box.set(new THREE.Vector3(-0.5, -0.5, -0.5), new THREE.Vector3(0.5, 0.5, 0.5));
      }
      this.framed = true;
      this.setPreset("cutaway");
    } else {
      // The camera stays put across designs and bodies, so comparisons share a viewpoint.
      if (this.preset === "eye") this.setPreset("eye");
      this.draw();
    }
  }

  setPreset(preset: Preset): void {
    if (!this.main) return;
    this.preset = preset;
    const { camera, controls } = this.main;
    const center = this.focus.getCenter(new THREE.Vector3());
    const radius = this.focus.getSize(new THREE.Vector3()).length() / 2 || 1;
    // A very narrow lens makes the side and front views read as elevations.
    camera.fov = preset === "side" || preset === "front" ? 8 : 35;
    camera.up.set(0, 1, 0);
    if (preset === "eye" && this.eye) {
      camera.fov = 70;
      camera.position.copy(vec(this.eye.from));
      controls.target.copy(vec(this.eye.to));
    } else {
      const direction = preset === "side" ? new THREE.Vector3(1, 0, 0)
        : preset === "front" ? new THREE.Vector3(0, 0, 1)
        : new THREE.Vector3(1, 0.55, 0.65).normalize();
      controls.target.copy(center);
      camera.position.copy(center).addScaledVector(direction, radius / Math.sin((camera.fov * Math.PI) / 360));
    }
    controls.update();
    this.draw();
  }

  get hasEye(): boolean {
    return Boolean(this.eye);
  }

  private draw(): void {
    if (!this.main || !this.plan) return;
    const { renderer, labels, camera } = this.main;
    const width = this.mainHost.clientWidth, height = this.mainHost.clientHeight;
    if (width && height) {
      renderer.setSize(width, height);
      labels.setSize(width, height);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      // Cut away everything on the camera's side of the body plane.
      const side = camera.position.x >= this.sectionX ? 1 : -1;
      renderer.clippingPlanes = this.section && this.preset !== "eye"
        ? [new THREE.Plane(new THREE.Vector3(-side, 0, 0), side * this.sectionX + 0.05)] : [];
      this.rig.visible = this.preset !== "eye"; // the eye sits inside its own marker
      renderer.render(this.scene, camera);
      labels.render(this.scene, camera);
      this.rig.visible = true;
    }
    const plan = this.plan.camera;
    const w = this.planHost.clientWidth, h = this.planHost.clientHeight;
    if (w && h) {
      const center = this.bounds.getCenter(new THREE.Vector3()), size = this.bounds.getSize(new THREE.Vector3());
      const half = Math.max(size.x / 2 / (w / h), size.z / 2, 0.2) * 1.15;
      Object.assign(plan, { left: -half * (w / h), right: half * (w / h), top: half, bottom: -half });
      plan.position.set(center.x, this.bounds.max.y + 5, center.z);
      plan.up.set(0, 0, -1);
      plan.lookAt(center.x, 0, center.z);
      plan.updateProjectionMatrix();
      this.plan.renderer.setSize(w, h);
      this.plan.renderer.render(this.scene, plan);
    }
  }

  private addNode(node: Node, frame: Frame | undefined, highlighted: boolean): void {
    const shape = geometry(node);
    const color = COLORS[node.role] ?? COLORS.other;
    const group = moved(frame?.transforms?.[node.id]);
    const opacity = node.marker ? 0.9 : node.role === "goal" ? 0.12 : highlighted ? 0.75 : 0.35;
    const mesh = solid(shape.geometry, color, opacity);
    if (highlighted) (mesh.material as THREE.MeshStandardMaterial).emissive.setHex(0x664400);
    this.place(group, mesh, shape);
    this.place(group, outline(shape.geometry, highlighted ? 0x000000 : color, false), shape);
    this.content.add(group);
    if (["wrist_target", "sight_mark", "actor", "door"].includes(node.role) || highlighted) {
      this.label(group, node.id.replaceAll("_", " "), shape.position.clone().add(new THREE.Vector3(0, node.role === "sight_mark" ? 0.06 : -0.04, 0)));
    }
  }

  private addBoundary(b: Boundary, color: number): void {
    const normal = vec(b.normal).normalize();
    const u = new THREE.Vector3().crossVectors(normal, new THREE.Vector3(0, 1, 0));
    if (u.lengthSq() < 1e-9) u.set(1, 0, 0);
    u.normalize();
    const v = new THREE.Vector3().crossVectors(normal, u);
    const points = Array.from({ length: 97 }, (_, i) => {
      const angle = (i / 96) * Math.PI * 2;
      return vec(b.center).addScaledVector(u, Math.cos(angle) * b.radius).addScaledVector(v, Math.sin(angle) * b.radius);
    });
    this.content.add(polyline(points, color, true));
  }

  private addRig(group: THREE.Group, attempt: Attempt, frame: Frame, color: number, opacity: number, surface: boolean): void {
    if (surface && attempt.surface) {
      const shape = geometry(attempt.surface);
      this.place(group, solid(shape.geometry, color, 0.6), shape);
      return;
    }
    const joints = frame.joints as Record<string, Vec>;
    for (const [a, b] of attempt.bones) {
      const shape = capsule(joints[a], joints[b], attempt.radius);
      this.place(group, solid(shape.geometry, color, opacity), shape);
      group.add(polyline([vec(joints[a]), vec(joints[b])], color, false));
    }
    for (const [name, point] of Object.entries(joints)) {
      // Shoulder and wrist already have their own marks.
      if (name !== "shoulder" && name !== "wrist" && opacity > 0.3) this.label(group, name, vec(point));
    }
  }

  private place(group: THREE.Object3D, object: THREE.Object3D, shape: ReturnType<typeof geometry>): void {
    object.position.copy(shape.position);
    if (shape.quaternion) object.quaternion.copy(shape.quaternion);
    group.add(object);
  }

  private label(group: THREE.Object3D, text: string, at: THREE.Vector3): void {
    const element = document.createElement("span");
    element.className = "label";
    element.textContent = text;
    const object = new CSS2DObject(element);
    object.position.copy(at);
    group.add(object);
  }
}

/** A group placed by a stored row-major transform, if there is one. */
function moved(matrix: Matrix | undefined): THREE.Group {
  const group = new THREE.Group();
  if (matrix) {
    group.matrixAutoUpdate = false;
    group.matrix.set(...matrix);
  }
  return group;
}

function solid(geometry: THREE.BufferGeometry, color: number, opacity: number): THREE.Mesh {
  return new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({
    color, transparent: opacity < 1, opacity, depthWrite: opacity >= 0.9, side: THREE.DoubleSide,
  }));
}

function outline(geometry: THREE.BufferGeometry, color: number, dashed: boolean): THREE.LineSegments {
  const material = dashed
    ? new THREE.LineDashedMaterial({ color, dashSize: 0.03, gapSize: 0.02 })
    : new THREE.LineBasicMaterial({ color });
  const lines = new THREE.LineSegments(new THREE.EdgesGeometry(geometry, 25), material);
  if (dashed) lines.computeLineDistances();
  return lines;
}

function polyline(points: THREE.Vector3[], color: number, dashed: boolean): THREE.Line {
  const material = dashed
    ? new THREE.LineDashedMaterial({ color, dashSize: 0.025, gapSize: 0.015, depthTest: false })
    : new THREE.LineBasicMaterial({ color, depthTest: false });
  const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(points), material);
  if (dashed) line.computeLineDistances();
  line.renderOrder = 2;
  return line;
}

function clear(group: THREE.Group): void {
  group.traverse((object) => {
    if (object instanceof CSS2DObject) object.element.remove();
    const item = object as THREE.Mesh;
    item.geometry?.dispose();
    for (const material of [item.material ?? []].flat()) material.dispose();
  });
  group.clear();
}
