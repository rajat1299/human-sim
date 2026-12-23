# human sim / full implementation specification

build the end state directly. these sections describe cooperating systems, not releases. all systems have work that can start against shared fixtures. a diagnostic shortcut cannot satisfy the full task contract. read context.md for intent, handoff.md for ownership, and experiment.json for the executable scenario the finished engine must support.

## 01 / the common representation

use a python monorepo with typed pydantic models, versioned json schema and generated typescript types. expose the same pure entry points to notebooks, the cli, workers and studio. use numpy for the reference path, pytorch for batched differentiable kinematics, mujoco for contact replay, opensim moco for independent selected biomechanical checks, ifcopenshell for ifc, three.js for viewing. use fastapi, postgres for durable job metadata, immutable blobs on local disk or s3-compatible storage, parquet for outcomes and chunked arrays for trajectories. local mode uses sqlite and a process pool through the same interfaces. pin tested versions and native builds. keep opensim and ifc in isolated workers if their dependency sets conflict.

canonical world is right-handed, x right, y up, z toward the observer. a person facing the cabinets looks down negative z. use metres, kilograms, seconds, radians, newtons, float64 for reference checks. transforms map local column vectors into parent frames, xyzw unit quaternions, row-major serialized matrices. retain source frame, scale, origin shift and inverse. convert fixture millimetres and degrees exactly once. reject nonfinite values, duplicate ids, invalid rotations, mixed units and dangling links. store immutable input revisions, never mutate a baseline.

| record | required content |
|---|---|
| scene | nodes with stable id, parent, local transform, render and collision assets, material, semantic roles, provenance, uncertainty, editable parameters and dependency edges |
| joint | parent and child, pivot, axis, limits, initial state, damping, friction, drive, latch and contact sites |
| human | identity coefficients, skeleton and surface refs, anatomical frames, landmarks, masses and inertia, joint envelopes, strength curves, mobility device, permitted strategies and provenance per field |
| task | actors, initial facts, goal predicates, temporal edges, alternatives, allowed contacts, loads, observation requirements, tolerances, timeout and scoring policy |
| trial | scene, task, human group, policy, uncertainty draw, seeds, solver config, validation scope and hashes of all assets |
| trajectory | monotonic timestamps, root transforms, joint states and velocities, object and device states, contacts with points, normals, forces, torques, gaze, active predicates and controls |
| check | predicate, scope, interval, measured value, threshold, units, signed margin, involved ids, evidence ref, status and reason |
| outcome | trial key, strategy attempts, witness or exclusion certificate, unresolved reasons, checks, timing, resource use and applicable validation record |
| patch | base digest, parameter edits, impacted ids, constraints, paired outcomes, evidence, reverse edits and reimport digest |

public operations — compile_scene(source, overrides), build_human(identity, capability), compile_task(spec, scene), plan(trial), verify(trial, trajectory), evaluate(experiment), optimize(experiment, design_space), replay(outcome), compare(a,b), export_patch(candidate). version the serialized boundary. plan proposes. verify recomputes from primary geometry and stored motion without trusting planner scores. replay loads the witness without reoptimizing.

## 02 / world and design compiler

support parametric assemblies, ifc, gltf and mesh input. implement a native parametric kitchen with constraints on wall support, clear openings, cabinet shells, shelf thickness, counter cutouts, sink, faucet, appliance swings, toe recess, handles, contents and usable storage. attach targets to local frames. derive collision, visual mesh, spatial index and editable dimensions from the same graph. move a shelf and its contents together. detect intersecting solids and orphaned hinges before launching a trial.

use the [ifcopenshell iterator](https://docs.ifcopenshell.org/ifcopenshell-python/geometry_processing.html) to extract geometry. retain global ids, instance transforms, representation ids, type and property sets. reconcile expected elements against successfully converted ones. test mapped instances, nested placements, millimetre and metre exports, georeferencing and missing solids. never double-apply world transforms. infer affordances from classes, properties and geometry. store confidence and evidence. ambiguous hinge side, payload, friction or mass needs an explicit override or a bounded scenario set. unbounded missing facts make dependent checks unresolved.

build a static triangle bvh and moving convex proxies with error bounds. broad phase swept boxes, narrow phase distance queries and continuous collision checks on interpolated rigid poses. use adaptive subdivision with velocity bounds for skinned surfaces. if separation cannot be bounded, escalate to finer geometry or return unknown. distinguish legal hand-handle contact from wrist-panel penetration by link, surface, time and contact mode. test thin obstacles crossed between samples and a door whose endpoints are clear.

## 03 / humans, capabilities and population

implement a gnm adapter using the linked guide. load v4 body through the numpy backend, record revision and model hash, cache locally and support offline replay. query identity region indices dynamically. sample standard normal skeletal latents and right-multiply by skeletal_pca_mapping. preserve latents and final coefficients. sample body residuals separately. do not treat raw per-bone deltas as standard normals. verify actual source axes, units and rest pose from the pinned implementation before conversion. use documented rig data or reconstruct centers from bind transforms and verify against posed output. never guess joint indices.

map bone-aligned controls to named anatomical frames, including shoulder girdle, elbow, wrist, pelvis, feet, eyes and fingers. helper joints follow skinning. fit a reduced planning rig and a detailed verification rig with landmark residuals. test neutral, isolated rotations, left/right mirroring, heel grounding, limb-length preservation, hand closure and seated posture. report surface disagreement across poses. geometry cannot supply strength, mass distribution, range of motion, fatigue, pain or strategy preferences. attach independently sourced capability profiles with applicability and uncertainty. missing values must propagate.

model wheelchair chassis, caster and wheel geometry, footrests, seat, brakes, handrim access and user attachment. enforce wheel rolling and steering constraints, seated support and transfers only when explicitly enabled. model walking aids as articulated contacts. separate a powered chair from manual propulsion. a body-device pair is a trial participant.

offer three sample modes. synthetic stress sets probe extreme combinations. measured individuals fit landmark distances with regularization and residual reports. population studies fit a joint distribution to licensed measurements with units, sampling frame and missingness documented. preserve covariance, validate held-out quantiles and correlations, inspect tail error and effective sample size (sum w)^2 / sum(w^2). marginal tables alone leave dependence uncertain. run alternative dependence assumptions. keep capability conditional data separate from geometric priors. save fixed cohorts and random draws across edits.

## 04 / tasks and motion

compile an authored task graph to predicates over world state. support sequences, alternatives, concurrency, invariants, deadlines and recovery. natural language may propose a graph with source references. reject unresolved objects and impossible preconditions before execution. the identical graph must run headlessly. each action declares preconditions, controls, permitted contacts, termination, state effects and failure evidence. a grasp changes the object attachment only after verified contact. release requires stable support or a verified handoff.

enumerate discrete choices of approach, hand, stance, object order and support contacts. plan walking steps or chair trajectories in configuration space with the moving door and payload. seed whole-body ik from prior witnesses, analytic reach and observed motions. solve bounded nonlinear trajectory optimization over root, joints, object poses, timing and contact forces. enforce joint coupling, nonpenetration, foot placement, gaze requirements, closed kinematic chains and grasp transforms. minimize normalized effort, jerk, time and deviation from observed motion only after hard constraints. record every term, scale and solver exit. use deterministic tie breaks and distinct seeds for alternate strategies.

for shared spaces plan each participant, detect spacetime conflicts and branch on yielding, waiting or rerouting. jointly refine near encounters. forbid interpenetration and resource double-use. require both goals by the deadline. test symmetric deadlock and a feasible passing bay. a plausible animation carries no decision authority.

fit a strategy choice model from observed approach and hand choices, including refusal or abandonment. start with a conditional logit over available strategies and participant random effects, compare with a learned trajectory proposal on held-out people and layouts. train a separate conditional completion model. sum choice probability times conditional completion across strategies including refusal. report unsupported contexts. keep learned proposals replaceable and subject to the same verifier.

## 05 / independent physical verification

build the verifier separately from the search code. reconstruct the trajectory from controls and initial conditions. compare forward replay with planned state at common times, refine the timestep, and report drift and residuals. implement checks as a registry with a domain, tolerances, uncertainty and evidence serializer.

- geometry. recompute self, scene, device and inter-person separation. exclude only named adjacent or allowed pairs. positive margin means satisfied, for example distance minus required clearance. expose closest features and time. include pose-dependent surface uncertainty, especially at shoulders and hips.
- dynamics. enforce M(q) qdd + bias = Sᵀ tau + Jᵀ forces with an unactuated floating base, gravity, friction cones, unilateral contacts, torque and speed envelopes. check force and moment balance, slip, payload orientation, contact impulses and energy drift. use [mujoco](https://mujoco.readthedocs.io/en/stable/computation/index.html) for forward replay. compare inverse estimates on measured trials with [opensim moco](https://opensimconfluence.atlassian.net/wiki/spaces/OpenSim/pages/53085686). document scale, segment and muscle model differences. agreement between engines does not validate a person.
- posture and effort. report time histories of joint angles, moment demand relative to sourced capacity, exposure duration and rest. separate quiet stance support checks from dynamically verified stepping. for prolonged work implement a calibrated fatigue and recovery state per muscle group. compare with observed endurance and perceived effort. suppress unsupported comfort predictions.
- manipulation. verify finger contact geometry, handle clearance, grasp wrench feasibility and slip throughout loaded movement. model door latch and hinge torque, drawer slides, changing load during filling and cup stability on release. represent fill by measured flow integrated over time while the spout overlaps the opening. update mass and center of mass. use a declared conservative tilt limit for spill screening. require a validated liquid model or measurements for claims beyond that proxy.
- perception. interpolate head and eye pose, cast rays to sampled task surfaces with occlusion by hands and moving objects. report visible fraction, projected angle and dwell within a defined gaze cone. record first blocker. recognition requires separate validation.
- numerics. maintain a versioned tolerance registry by predicate with source, physical units and sensitivity sweep. if a measured margin plus/minus uncertainty crosses a threshold, label it unresolved. never silently inflate limits to gain convergence.

trial states are pass, fail, unknown and error. pass requires a complete independently verified witness for all required predicates. fail requires an exclusion bound or exhaustive coverage of the declared admissible choices with sound rejection. a colliding attempt is a failed attempt. when unsearched alternatives remain, the trial is unknown. malformed inputs and infrastructure faults are error. distinguish budget exhaustion, missing evidence and unsupported domains. report the earliest observed violation separately from any claim about causation. test causal explanations by changing one constraint and rerunning.

## 06 / paired experiments and inverse design

freeze scenario, cohort, strategy policy, uncertainty draws and budget. pair by participant group, task and draw. retain failed jobs in denominators. for weights normalized over all assigned trials, report verified mass p, excluded mass f, unresolved u and error e. bounds on feasible mass are [p, 1-f]. an error prevents publishing a final recommendation. for paired change use each trial's lower and upper feasibility indicators. sum weighted candidate lower minus baseline upper for a conservative lower change, and reverse bounds for the upper. identical cached evidence has zero change. show the full 4 by 4 transition table and losses by prespecified group. bootstrap participants or independent encounter clusters, preserving pairs and repeated observations. report sampling intervals separately from solver uncertainty. never present synthetic resampling as demographic confidence.

compile editable variables and constraints from the scene. vary cabinet height/depth, hinges, handles, counter, aisle, storage allocation and appliance placement. lock structural walls, required storage, budget and manufacturing increments. score task completion, exposure, throughput, intervention cost and worst-group losses separately. expose a pareto frontier. no silent weighted average.

search discrete edits by enumeration or mixed-integer proposals and continuous edits by differentiable proxy gradients or derivative-free search across contact changes. cache unaffected results. screen cheaply only with admissible exclusion bounds or explicitly provisional ranking. retain diverse candidates and audit screened-out samples. rerun finalists with detailed physics, held-out identities and nuisance perturbations to stance, friction, load and geometry. require a positive conservative improvement on the specified primary objective and no violation of declared group or cost constraints to recommend automatically. otherwise show tradeoffs or abstain. never treat a local optimum as a global guarantee.

export a reviewable edit set and issue locations linked to source elements. write only supported parametric changes to a copy. for unsupported edits export instructions and mark them unapplied. reimport the copy and compare geometry, placements, untouched ids, semantics and rerun results before accepting. refuse stale base revisions. preserve a reverse patch.

## 07 / execution and studio

cache keys include canonical inputs, code revision, native libraries, solver limits, hardware precision, seeds and asset hashes. use a dependency graph from source element through scene features to trial and report. edits can affect previously empty space. invalidate paths crossing both old and new swept bounds, plus visibility rays, contact dependencies and alternative strategy costs. default to full invalidation when uncertain. compare incremental results with clean reruns in ci.

workers claim leased jobs, heartbeat, checkpoint at strategy boundaries and commit atomically by trial key. deduplicate retries, preserve attempt logs, bound cpu/gpu memory and support cancellation. batch coarse tests on gpu, use cpu reference checks for disputed boundaries, stream detailed trials and store witness chunks on demand. report wall time, hardware, peak memory, cache hit rate, throughput, unknown rates and cost by solver. benchmark 1, 32 and 1,000 identities with cold and warm cache. fixed benchmark seeds across revisions. verify numerical equivalence within declared tolerances. do not promise real-time full physics.

expose post /experiments, get /runs/{id}, /events, /outcomes and /witnesses/{id}, post /comparisons, /optimizations and /patches/preview. add schema versions, idempotency keys, paged filters, resumable event offsets, cancellation and per-project access controls. validate uploads in isolated workers with resource limits. keep measured people, consent records and raw video separate from shareable results. support deletion through derived caches and logs. no raw participant data in git or test fixtures.

studio layout — a large synchronized 3d cutaway and plan view, task timeline underneath, evidence inspector alongside. pick a heatmap cell to filter bodies and show its denominator. scrub to nearest collision, toggle reduced rig versus verified surface, visualize force vectors and sight rays, switch eyes, overlay design changes, inspect strategy alternatives. link every displayed number to a check and version. use symbols as well as color. show provisional results separately and invalidate stale overlays during edits. support keyboard navigation, tabular alternatives and offline report bundles. the renderer reads stored results and never calculates authoritative outcomes.

## 08 / verification and research infrastructure

maintain three independent suites.

1. mathematical fixtures. run oracle.py locally. kitchen.json uses millimetres, fixed right shoulder, planar elbow in the yz plane, two 35 mm radius arm capsules and a point wrist. dy translates both shelf and targets. target_dz translates only the targets. extra boxes are world-fixed. both elbow branches are allowed. outer margin is summed link length minus target distance. use the law of cosines, both circle intersections, exact capsule-box separation and segment-box intersection. expected.json gives one valid witness, not the only permitted one. compare margins within 0.01 mm. test inner reach bound, tangency, parallel rays, blocked elbow, occluded mark, nonfinite inputs and frame round trips. do not import the oracle into production.
2. integrated simulation. construct known-solvable trajectories by forward motion and recover task success. include deliberately impossible cases with analytical certificates, a reachable wrist with an impossible grip, mid-swing collisions, foot sliding, a chair with blocked footrests, two agents competing for one resource and an edit that harms a subgroup. seed defects into the planner and ensure the independent verifier catches them. compare changes under mirrored scenes and equivalent unit systems. run the complete kitchen, workstation and shared aisle through cli and studio from the same artifact hashes.
3. physical validity. build an adjustable measured rig and collect consented trials under an appropriate reviewed protocol. register target populations, tasks, stopping rules, instruments, reference measurements and acceptable error bands before fitting. synchronize calibrated cameras or motion capture, force plates, handle load cells and object tracking. record unsuccessful attempts, chosen stance, strategy, duration and reported effort. keep participants and layouts disjoint across training, tuning and locked evaluation. plan sample size from pilot variance, desired precision and subgroup coverage. compare height-only, linked-arm, gnm geometry and full dynamics on identical trials. measure false feasible and false infeasible rates, abstention, endpoint and trajectory errors, force residuals, strategy log loss, probability calibration and predicted versus observed design ranking. include uncertainty by group and publish failures. a metric is eligible only inside its validated domain and predeclared error budget.

external dependencies are real work items. acquire rights for measurement and motion datasets, source capability and material parameters, arrange instrumentation and participant access, and obtain representative ifc exports. maintain a registry with license, version, population, measurement definition, uncertainty and exclusions. agents can implement importers, synthetic controls, protocol templates and validation reports immediately. absent evidence must appear as missing, never as fabricated trial results.

## 09 / completion contract

the command surface below is a target for implementation. only oracle.py is supplied as runnable code.

```sh
hs validate experiment.json
hs run experiment.json --output runs/kitchen
hs verify runs/kitchen --independent
hs optimize runs/kitchen --output runs/designs
hs compare runs/kitchen runs/designs --paired
hs studio runs/kitchen
hs export runs/designs --review-only
hs benchmark --suite complete
```

the end-to-end test imports the kitchen, resolves all referenced assets, runs the whole task under every required policy, compares designs on paired cohorts, replays a witness without the solver, reproduces one failure and one unknown, checks validity labels, reviews and reimports an edit and reruns the assertions. include a second author-created task with no code changes and a cross-machine replay. a missing dataset may leave a research result unvalidated. it cannot silently convert a partial implementation into a completed engine.
