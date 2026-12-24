// stdin: {positions: [x,y,z,...], parts: [{indices, target}]}; stdout: the kept indices.
// Each part keeps its border, so the parts still meet after simplification.
import { readFileSync } from "node:fs";
import { MeshoptSimplifier } from "meshoptimizer/simplifier";

await MeshoptSimplifier.ready;
const { positions, parts } = JSON.parse(readFileSync(0, "utf8"));
const points = new Float32Array(positions);
const kept = [];
for (const { indices, target } of parts) {
  // about two triangles to a vertex
  const [out] = MeshoptSimplifier.simplify(new Uint32Array(indices), points, 3, target * 6, 1, ["LockBorder"]);
  kept.push(...out);
}
process.stdout.write(JSON.stringify(kept));
