// Ambient occlusion from the depth of the frame: the soft shade where things meet. It works at
// half size and is smoothed without crossing edges. three 0.188 ships none for WebGL.
import * as THREE from "three";
import { FullScreenQuad, Pass } from "three/examples/jsm/postprocessing/Pass.js";

const VERTEX = "varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }";

const COMMON = `
  uniform sampler2D tDepth; uniform mat4 uInverse; uniform vec2 uTexel; varying vec2 vUv;
  vec3 viewAt(vec2 uv) {
    vec4 p = uInverse * vec4(vec3(uv, texture2D(tDepth, uv).x) * 2.0 - 1.0, 1.0);
    return p.xyz / p.w;
  }`;

const OCCLUSION = `${COMMON}
  uniform float uRadius, uScale, uAspect;
  void main() {
    vec3 p = viewAt(vUv);
    // the surface normal from the neighbours on the nearer side, so edges stay sharp
    vec3 r = viewAt(vUv + vec2(uTexel.x, 0.0)) - p, l = p - viewAt(vUv - vec2(uTexel.x, 0.0));
    vec3 u = viewAt(vUv + vec2(0.0, uTexel.y)) - p, d = p - viewAt(vUv - vec2(0.0, uTexel.y));
    vec3 n = normalize(cross(abs(r.z) < abs(l.z) ? r : l, abs(u.z) < abs(d.z) ? u : d));
    float reach = uRadius * uScale / -p.z;
    float turn = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715)))) * 6.2831853;
    float hidden = 0.0;
    for (int i = 0; i < SAMPLES; i++) {
      float t = (float(i) + 0.5) / float(SAMPLES), a = turn + float(i) * 2.3999632;
      vec3 v = viewAt(vUv + vec2(cos(a) / uAspect, sin(a)) * reach * t) - p;
      float far = dot(v, v);
      hidden += max(dot(v, n) - 0.006, 0.0) / (far + 0.002) * max(1.0 - far / (uRadius * uRadius * 2.0), 0.0);
    }
    gl_FragColor = vec4(vec3(clamp(1.0 - hidden * 2.0 * uRadius / float(SAMPLES), 0.0, 1.0)), 1.0);
  }`;

const APPLY = `${COMMON}
  uniform sampler2D tColour, tAo; uniform float uStrength; uniform vec3 uTint;
  void main() {
    float here = viewAt(vUv).z, sum = 0.0, weight = 0.0;
    for (int x = -2; x <= 2; x++) {
      for (int y = -2; y <= 2; y++) {
        vec2 at = vUv + vec2(x, y) * uTexel * 1.6;
        float w = max(1.0 - abs(viewAt(at).z - here) * 14.0, 0.001);
        sum += texture2D(tAo, at).r * w; weight += w;
      }
    }
    float ao = pow(sum / weight, uStrength);
    vec4 colour = texture2D(tColour, vUv);
    // one broken pixel would be spread over the whole frame by the bloom
    if (!(dot(colour.rgb, vec3(1.0)) < 1e4)) colour.rgb = vec3(0.0);
    // shade is warm, as it is in a room with a wooden floor
    gl_FragColor = vec4(colour.rgb * mix(uTint, vec3(1.0), ao), colour.a);
  }`;

export class AoPass extends Pass {
  private half = new THREE.WebGLRenderTarget(1, 1);
  private find: THREE.ShaderMaterial;
  private apply: THREE.ShaderMaterial;
  private quad = new FullScreenQuad();

  constructor(private camera: THREE.PerspectiveCamera, samples: number) {
    super();
    const shared = { tDepth: { value: null }, uInverse: { value: new THREE.Matrix4() }, uTexel: { value: new THREE.Vector2() } };
    this.find = new THREE.ShaderMaterial({
      vertexShader: VERTEX, fragmentShader: OCCLUSION, defines: { SAMPLES: samples },
      uniforms: { ...shared, uRadius: { value: 0.24 }, uScale: { value: 1 }, uAspect: { value: 1 } },
    });
    this.apply = new THREE.ShaderMaterial({
      vertexShader: VERTEX, fragmentShader: APPLY,
      uniforms: { ...shared, tColour: { value: null }, tAo: { value: this.half.texture }, uStrength: { value: 1.5 },
        uTint: { value: new THREE.Color(0.16, 0.09, 0.05) } },
    });
  }

  override setSize(width: number, height: number): void {
    this.half.setSize(Math.ceil(width / 2), Math.ceil(height / 2));
    this.find.uniforms.uTexel.value.set(2 / width, 2 / height);
  }

  override render(renderer: THREE.WebGLRenderer, write: THREE.WebGLRenderTarget, read: THREE.WebGLRenderTarget): void {
    const u = this.find.uniforms;
    u.tDepth.value = read.depthTexture;
    u.uInverse.value.copy(this.camera.projectionMatrixInverse);
    u.uAspect.value = this.camera.aspect;
    u.uScale.value = this.camera.projectionMatrix.elements[5] / 2;
    this.apply.uniforms.tColour.value = read.texture;
    this.quad.material = this.find;
    renderer.setRenderTarget(this.half);
    this.quad.render(renderer);
    this.quad.material = this.apply;
    renderer.setRenderTarget(write);
    this.quad.render(renderer);
  }

  override dispose(): void {
    this.half.dispose();
    this.find.dispose();
    this.apply.dispose();
    this.quad.dispose();
  }
}
