// The 3D world of the story: renderer, set, people and camera. It draws what it is told to,
// once; it keeps no clock and decides nothing about anyone.
import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { ShaderPass } from "three/examples/jsm/postprocessing/ShaderPass.js";
import { LineMaterial } from "three/examples/jsm/lines/LineMaterial.js";
import { LineSegments2 } from "three/examples/jsm/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/examples/jsm/lines/LineSegmentsGeometry.js";
import type { Design1 as Design } from "./bundle";
import { Person, type Look } from "./people";
import { BACKDROP, backdrop, boundsOf, decorations, drawNode, environment, materials, placeDecorations, sideWall, stage, sun, wallTrim, type Materials } from "./set";
import { geometry } from "./view";
import { AoPass } from "./ao";

export type Quality = "high" | "medium" | "low";

export interface Shot {
  from: THREE.Vector3;      // direction from the subject towards the camera
  points: THREE.Vector3[];  // what must be in view
  rect: [number, number, number, number]; // left, bottom, right, top of the free screen, -1..1
  fov: number;
}
export interface Camera { position: THREE.Vector3; target: THREE.Vector3; fov: number; shift: THREE.Vector2; blur: number }

/** The nearest place from which every point of a shot lies inside its rectangle of the screen. */
export function aim(shot: Shot, aspect: number, blur = 1): Camera {
  const back = shot.from.clone().normalize();
  const right = new THREE.Vector3(0, 1, 0).cross(back).normalize();
  const up = back.clone().cross(right);
  const [x0, y0, x1, y1] = shot.rect;
  const tanUp = Math.tan((shot.fov * Math.PI) / 360);
  const middle = new THREE.Box3().setFromPoints(shot.points).getCenter(new THREE.Vector3());
  const axis = (along: THREE.Vector3, tan: number) => {
    let high = -Infinity, low = Infinity;
    for (const point of shot.points) {
      const p = point.clone().sub(middle);
      high = Math.max(high, p.dot(along) + tan * p.dot(back));
      low = Math.min(low, p.dot(along) - tan * p.dot(back));
    }
    return { distance: (high - low) / (2 * tan), centre: (high + low) / 2 };
  };
  const x = axis(right, tanUp * aspect * ((x1 - x0) / 2)), y = axis(up, tanUp * ((y1 - y0) / 2));
  const target = middle.addScaledVector(right, x.centre).addScaledVector(up, y.centre);
  const position = target.clone().addScaledVector(back, Math.max(x.distance, y.distance));
  return { position, target, fov: shot.fov, shift: new THREE.Vector2((x0 + x1) / 2, (y0 + y1) / 2), blur };
}

export function between(a: Camera, b: Camera, t: number, lift = 0): Camera {
  const position = a.position.clone().lerp(b.position, t);
  position.y += Math.sin(Math.PI * t) * lift;
  return {
    position, target: a.target.clone().lerp(b.target, t), fov: a.fov + (b.fov - a.fov) * t,
    shift: a.shift.clone().lerp(b.shift, t), blur: a.blur + (b.blur - a.blur) * t,
  };
}

/** The soft top and bottom of a photographed model, and a gentle darkening at the corners. */
const FINISH = {
  uniforms: {
    tDiffuse: { value: null }, uFocus: { value: 0.5 }, uBlur: { value: 1 }, uPixel: { value: new THREE.Vector2() },
  },
  vertexShader: "varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
  fragmentShader: `
    uniform sampler2D tDiffuse; uniform float uFocus, uBlur; uniform vec2 uPixel; varying vec2 vUv;
    void main() {
      float away = smoothstep(0.26, 0.62, abs(vUv.y - uFocus));
      float radius = away * uBlur;
      vec4 colour = texture2D(tDiffuse, vUv);
      if (radius > 0.02) {
        vec4 sum = colour; float weight = 1.0;
        for (int i = 1; i < 24; i++) {
          float a = float(i) * 2.39996, r = sqrt(float(i) / 24.0);
          sum += texture2D(tDiffuse, vUv + vec2(cos(a), sin(a)) * r * radius * uPixel * 7.0); weight += 1.0;
        }
        colour = sum / weight;
      }
      vec2 d = vUv - 0.5;
      colour.rgb *= 1.0 - 0.2 * smoothstep(0.32, 0.8, length(d * vec2(1.0, 0.85)));
      gl_FragColor = colour;
    }`,
};

const DISCS: Record<Exclude<Look, "own">, number> = { managed: 0x1f4fd8, reach: 0xc2334d, unsure: 0x5b6478, none: 0x14213d };

function disc(look: Exclude<Look, "own">): THREE.Group {
  const group = new THREE.Group();
  const flat = (shape: THREE.BufferGeometry, colour: number, y = 0) => {
    const material = new THREE.MeshBasicMaterial({ color: colour, transparent: true, depthWrite: false, toneMapped: false });
    const out = new THREE.Mesh(shape.rotateX(-Math.PI / 2), material);
    out.position.y = y;
    out.renderOrder = 1;
    group.add(out);
  };
  const colour = DISCS[look];
  if (look === "managed") {
    flat(new THREE.CircleGeometry(0.21, 40), colour);
    flat(new THREE.RingGeometry(0.228, 0.255, 40), colour);
  } else if (look === "reach") {
    flat(new THREE.CircleGeometry(0.235, 40), colour);
    for (const turn of [Math.PI / 4, -Math.PI / 4]) flat(new THREE.PlaneGeometry(0.37, 0.048).rotateZ(turn), 0xffffff, 0.001);
  } else {
    const dashes = look === "unsure" ? 10 : 24;
    // one shape for the whole ring, so that a crowd of them is cheap to draw
    flat(mergeGeometries(Array.from({ length: dashes }, (_, i) =>
      new THREE.RingGeometry(0.19, 0.215, 5, 1, (i / dashes) * Math.PI * 2, (Math.PI * 2 / dashes) * 0.55))), colour);
  }
  return group;
}

/** Text pinned to a place in the room. */
export interface Label { text: string; at: THREE.Vector3; kind: "name" | "measure" }

export class World {
  readonly renderer: THREE.WebGLRenderer;
  readonly scene = new THREE.Scene();
  readonly camera = new THREE.PerspectiveCamera(30, 1, 0.1, 90);
  quality: Quality;
  private materials: Materials;
  private composer?: EffectComposer;
  private bloom?: UnrealBloomPass;
  private finish?: ShaderPass;
  private sunlight: THREE.SpotLight;
  private room = new THREE.Group();
  private cut = new THREE.Plane(new THREE.Vector3(0, -1, 0), 3); // everything of the side wall above this is cut away
  private nodes = new Map<string, THREE.Group>();
  private decor: THREE.Group;
  private extras = new THREE.Group(); // ghost outlines and measuring lines
  private lines: LineMaterial[] = [];
  private discs: Partial<Record<Exclude<Look, "own">, THREE.Group>>[] = [];
  private halos: THREE.Mesh[] = [];
  private labelHost = document.createElement("div");
  private labels: Label[] = [];
  private design?: Design;
  private width = 0;
  private height = 0;
  private pinned = false;
  view?: Camera;

  /** Throws when WebGL cannot start. */
  constructor(private host: HTMLElement, readonly people: Person[], asked: Quality | null) {
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2", { antialias: true, preserveDrawingBuffer: true, powerPreference: "high-performance" });
    if (!gl) throw new Error("WebGL 2 is not available");
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    const software = /swiftshader|software|llvmpipe/i.test(String(info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : ""));
    this.pinned = asked !== null;
    this.quality = asked ?? (software ? "low" : "high");
    this.renderer = new THREE.WebGLRenderer({ canvas, context: gl, antialias: true, preserveDrawingBuffer: true });
    this.renderer.toneMapping = THREE.NeutralToneMapping;
    this.renderer.toneMappingExposure = 0.94;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer.shadowMap.autoUpdate = false;
    this.renderer.localClippingEnabled = true;
    canvas.setAttribute("role", "img");
    this.labelHost.className = "s-labels";
    this.labelHost.setAttribute("aria-hidden", "true");
    host.append(canvas, this.labelHost);

    this.materials = materials();
    this.scene.background = backdrop();
    this.scene.fog = new THREE.Fog(BACKDROP, 17, 34);
    this.scene.environment = environment(this.renderer);
    const { light, target } = sun();
    this.sunlight = light;
    const fill = new THREE.DirectionalLight(0xfff0dd, 0.25);
    fill.position.set(5, 3, 6);
    this.decor = decorations(this.materials);
    this.scene.add(light, target, fill, new THREE.HemisphereLight(0xf6f1ea, 0xb58a63, 0.5),
      stage(), wallTrim(this.materials), sideWall(this.materials, this.cut), this.decor, this.room, this.extras);
    for (const person of people) this.scene.add(person.group);
    this.discs = people.map(() => ({}));
    this.tier();
  }

  get canvas(): HTMLCanvasElement {
    return this.renderer.domElement;
  }

  /** Builds the post-processing and shadow sizes of the current quality. */
  private tier(): void {
    this.composer?.passes.forEach((pass) => pass.dispose());
    this.composer?.dispose();
    this.composer = this.bloom = this.finish = undefined;
    const q = this.quality;
    this.renderer.setPixelRatio(q === "high" ? Math.min(devicePixelRatio, 2) : q === "medium" ? Math.min(devicePixelRatio, 1.25) : 1);
    this.sunlight.shadow.mapSize.setScalar(q === "high" ? 4096 : q === "medium" ? 2048 : 1024);
    this.sunlight.shadow.map?.dispose();
    this.sunlight.shadow.map = null as never;
    this.renderer.shadowMap.needsUpdate = true;
    this.width = 0; // forces a resize
    if (q === "low") return;
    const target = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, samples: 4, depthTexture: new THREE.DepthTexture(1, 1) });
    const composer = new EffectComposer(this.renderer, target);
    composer.addPass(new RenderPass(this.scene, this.camera));
    composer.addPass(new AoPass(this.camera, q === "high" ? 20 : 10));
    if (q === "high") {
      this.bloom = new UnrealBloomPass(new THREE.Vector2(256, 256), 0.18, 0.4, 1.5);
      composer.addPass(this.bloom);
    }
    composer.addPass(new OutputPass());
    this.finish = new ShaderPass(FINISH);
    composer.addPass(this.finish);
    this.composer = composer;
  }

  /** After the graphics context comes back: what only lived on the graphics card is made again. */
  restore(): void {
    this.scene.environment?.dispose();
    this.scene.environment = environment(this.renderer);
    this.tier();
  }

  /** Drops a level of quality when frames come too slowly, unless one was asked for. */
  slow(): void {
    if (this.pinned || this.quality === "low") return;
    this.quality = this.quality === "high" ? "medium" : "low";
    this.tier();
  }

  private resize(): void {
    const width = this.host.clientWidth, height = this.host.clientHeight;
    if (width === this.width && height === this.height) return;
    [this.width, this.height] = [width, height];
    this.renderer.setSize(width, height);
    this.composer?.setPixelRatio(this.renderer.getPixelRatio());
    this.composer?.setSize(width, height);
    this.finish?.uniforms.uPixel.value.set(1 / width, 1 / height);
    for (const line of this.lines) line.resolution.set(width, height);
  }

  /** Builds the kitchen as this design stores it. */
  kitchen(design: Design): void {
    this.design = design;
    placeDecorations(this.decor, design);
    for (const group of this.nodes.values()) {
      group.traverse((o) => (o as THREE.Mesh).geometry?.dispose());
    }
    this.room.clear();
    this.nodes.clear();
    for (const node of design.scene) {
      const drawn = drawNode(node, this.materials);
      if (!drawn.length) continue;
      const group = new THREE.Group();
      group.matrixAutoUpdate = false;
      group.add(...drawn);
      this.nodes.set(node.id, group);
      this.room.add(group);
    }
  }

  get stored(): Design {
    return this.design!;
  }

  /** Moves stored things: a motion's own transforms, and a slide towards another design. */
  moveNodes(transforms: Record<string, THREE.Matrix4> = {}, offsets: Record<string, THREE.Vector3> = {}): void {
    for (const [id, group] of this.nodes) {
      const matrix = transforms[id];
      if (matrix) group.matrix.copy(matrix);
      else group.matrix.identity();
      const offset = offsets[id];
      if (offset) group.matrix.premultiply(new THREE.Matrix4().makeTranslation(offset.x, offset.y, offset.z));
      group.matrixWorldNeedsUpdate = true;
    }
  }

  /** The disc under a person's feet that says their result, with the figure's own colours. */
  result(i: number, look: Look, mix: number, glow = 0, feet?: THREE.Vector3): void {
    this.people[i].look(look, mix, glow);
    this.halo(i, glow, feet);
    const discs = this.discs[i];
    for (const group of Object.values(discs)) group.visible = false;
    if (look === "own" || mix <= 0.01 || !feet) return;
    let group = discs[look];
    if (!group) this.scene.add((group = discs[look] = disc(look)));
    group.visible = true;
    group.position.copy(feet).y += 0.006;
    group.scale.setScalar(0.6 + 0.4 * Math.min(mix, 1) + 0.12 * glow);
    for (const child of group.children as THREE.Mesh[]) (child.material as THREE.MeshBasicMaterial).opacity = Math.min(mix, 1) * 0.92;
  }

  /** A warm pool of light round someone who is being pointed out. */
  private halo(i: number, strength: number, feet?: THREE.Vector3): void {
    let halo = this.halos[i];
    if (strength <= 0.02 || !feet) {
      if (halo) halo.visible = false;
      return;
    }
    if (!halo) {
      const spot = document.createElement("canvas");
      spot.width = spot.height = 128;
      const g = spot.getContext("2d")!;
      const fade = g.createRadialGradient(64, 64, 0, 64, 64, 64);
      fade.addColorStop(0, "rgba(255,255,255,1)");
      fade.addColorStop(0.55, "rgba(255,240,190,0.85)");
      fade.addColorStop(1, "rgba(255,220,120,0)");
      g.fillStyle = fade;
      g.fillRect(0, 0, 128, 128);
      halo = this.halos[i] = new THREE.Mesh(new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({
        map: new THREE.CanvasTexture(spot), color: 0xffd34d, transparent: true, depthWrite: false, toneMapped: false,
      }));
      this.scene.add(halo);
    }
    halo.visible = true;
    halo.position.copy(feet).y += 0.004;
    halo.scale.setScalar(0.75 + 0.35 * strength);
    (halo.material as THREE.MeshBasicMaterial).opacity = Math.min(strength * 2, 1);
  }

  /** Dashed outlines of where today's things were, and measuring lines from there to here. */
  marks(ghosts: Design["scene"], measures: { from: THREE.Vector3; to: THREE.Vector3 }[]): void {
    this.extras.traverse((o) => (o as THREE.Mesh).geometry?.dispose());
    for (const line of this.lines) line.dispose();
    this.extras.clear();
    this.lines = [];
    const line = (points: number[], options: ConstructorParameters<typeof LineMaterial>[0]) => {
      const material = new LineMaterial({ color: 0x14213d, linewidth: 2, depthTest: false, transparent: true, ...options });
      material.resolution.set(this.width || 1, this.height || 1);
      const out = new LineSegments2(new LineSegmentsGeometry().setPositions(points), material);
      out.computeLineDistances();
      out.renderOrder = 80;
      this.extras.add(out);
      this.lines.push(material);
    };
    for (const node of ghosts) {
      const shape = geometry(node);
      const edges = new THREE.EdgesGeometry(shape.geometry, 25);
      edges.translate(shape.position.x, shape.position.y, shape.position.z);
      const points = Array.from(edges.getAttribute("position").array);
      if (node.role === "cup") {
        // A round cup has no upright edges of its own, so draw four.
        const { min, max } = boundsOf(node), x = (min.x + max.x) / 2, z = (min.z + max.z) / 2;
        for (const [px, pz] of [[min.x, z], [max.x, z], [x, min.z], [x, max.z]]) points.push(px, min.y, pz, px, max.y, pz);
      }
      // an outline stays behind what stands in front of it; only the measuring lines lie over all
      line(points, { dashed: true, dashSize: 0.018, gapSize: 0.012, depthTest: true });
      edges.dispose();
      shape.geometry.dispose();
    }
    for (const { from, to } of measures) {
      const along = to.clone().sub(from).normalize();
      const across = along.clone().cross(new THREE.Vector3(1, 0, 0)).normalize().multiplyScalar(0.022);
      line([from, to, from.clone().add(across), from.clone().sub(across), to.clone().add(across), to.clone().sub(across)]
        .flatMap((p) => p.toArray()), { linewidth: 3, color: 0x1f4fd8 });
    }
  }

  setLabels(labels: Label[]): void {
    this.labels = labels;
    while (this.labelHost.childElementCount < labels.length) this.labelHost.append(document.createElement("span"));
    [...this.labelHost.children].forEach((element, i) => {
      const label = labels[i];
      (element as HTMLElement).hidden = !label;
      if (!label) return;
      element.className = `s-label ${label.kind}`;
      element.textContent = label.text;
    });
  }

  /** Which person is under this point of the screen, or -1. */
  pick(x: number, y: number): number {
    const box = this.canvas.getBoundingClientRect();
    const ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2(((x - box.left) / box.width) * 2 - 1, 1 - ((y - box.top) / box.height) * 2), this.camera);
    let best = -1, nearest = Infinity;
    this.people.forEach((person, i) => {
      if (!person.group.visible || !person.points) return;
      const [px, , pz] = person.points.pelvis;
      const head = person.top();
      const feet = new THREE.Vector3(px, head.y - person.stature + 0.1, pz);
      const on = new THREE.Vector3();
      const miss = Math.sqrt(ray.ray.distanceSqToSegment(feet, head.setY(head.y - 0.12), on));
      const distance = on.distanceTo(ray.ray.origin);
      if (miss < 0.23 && distance < nearest) [best, nearest] = [i, distance];
    });
    return best;
  }

  private frame(view: Camera): void {
    this.resize();
    const { width, height, camera } = this;
    camera.fov = view.fov;
    camera.aspect = width / height;
    camera.position.copy(view.position);
    camera.lookAt(view.target);
    camera.setViewOffset(width, height, -view.shift.x * width / 2, view.shift.y * height / 2, width, height);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
  }

  /** The part of the screen these points cover from this camera, -1..1. */
  onScreen(view: Camera, points: THREE.Vector3[]): THREE.Box2 {
    this.frame(view);
    const out = new THREE.Box2();
    for (const point of points) {
      const p = point.clone().project(this.camera);
      out.expandByPoint(new THREE.Vector2(p.x, p.y));
    }
    return out;
  }

  /** Draws one frame from this camera. `moved` says that shadows must be drawn again. */
  render(view: Camera, moved: boolean): void {
    this.view = view;
    this.frame(view);
    const { width, height, camera } = this;
    if (!width || !height) return;
    // The side wall comes down where the camera is behind the room or beyond that wall.
    const clear = (from: number, to: number, v: number) => THREE.MathUtils.smoothstep(v, from, to);
    this.cut.constant = 0.12 + 2.5 * clear(-2.7, -1.9, view.position.x) * clear(0.3, 1.8, view.position.z);
    // The haze begins beyond what is being looked at, however far the camera has to stand.
    const reach = view.position.distanceTo(view.target), fog = this.scene.fog as THREE.Fog;
    [fog.near, fog.far] = [reach + 7, reach + 26];
    if (moved) this.renderer.shadowMap.needsUpdate = true;
    if (this.finish) {
      this.finish.uniforms.uFocus.value = 0.5 + view.shift.y / 2;
      this.finish.uniforms.uBlur.value = view.blur;
    }
    if (this.composer) this.composer.render();
    else this.renderer.render(this.scene, camera);
    this.labels.forEach((label, i) => {
      const element = this.labelHost.children[i] as HTMLElement;
      const p = label.at.clone().project(camera);
      // a name stays wholly on the screen
      const half = element.offsetWidth / 2 + 6;
      const x = Math.min(Math.max(((p.x + 1) / 2) * width, half), width - half);
      element.style.transform = `translate(-50%, -50%) translate(${x}px, ${((1 - p.y) / 2) * height}px)`;
    });
  }
}
