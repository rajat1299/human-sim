export type Action = {
  readonly id: string;
  readonly op: string;
  readonly target: string;
  readonly after?: ReadonlyArray<string>;
  readonly actor?: string;
  readonly choice?: string | null;
  readonly recovers?: string | null;
  readonly deadline_s?: number | null;
  readonly uses?: ReadonlyArray<string>;
  readonly via?: string | null;
  readonly to?: string | null;
  readonly volume_m3?: number | null;
};

export type AssetHashes = {
  readonly scene: string | null;
  readonly task: string | null;
  readonly humans: Readonly<Record<string, string | null>>;
};

export type Attempt = {
  readonly id: string;
  readonly strategy: string;
  readonly status: "pass" | "fail" | "unknown" | "error";
  readonly reasons: ReadonlyArray<string>;
  readonly trajectory: Trajectory | null;
  readonly checks: ReadonlyArray<Check>;
};

export type Body = {
  readonly id: string;
  readonly right_shoulder: readonly [number, number, number];
  readonly eye_midpoint: readonly [number, number, number];
  readonly upper_arm: number;
  readonly forearm: number;
  readonly capsule_radius: number;
};

export type Box = {
  readonly id: string;
  readonly min: readonly [number, number, number];
  readonly max: readonly [number, number, number];
};

export type Check = {
  readonly schema: "human-sim.check.v1";
  readonly predicate: string;
  readonly scope: string;
  readonly interval: readonly [number, number];
  readonly measured: number | null;
  readonly threshold: number | null;
  readonly units: string;
  readonly margin: number | null;
  readonly involved_ids: ReadonlyArray<string>;
  readonly evidence: string | null;
  readonly status: "pass" | "fail" | "unknown" | "error";
  readonly reason: string;
};

export type CompiledStep = {
  readonly id: string;
  readonly op: string;
  readonly target: string;
  readonly after?: ReadonlyArray<string>;
  readonly actor?: string;
  readonly choice?: string | null;
  readonly recovers?: string | null;
  readonly deadline_s?: number | null;
  readonly uses?: ReadonlyArray<string>;
  readonly via?: string | null;
  readonly to?: string | null;
  readonly volume_m3?: number | null;
  readonly preconditions: ReadonlyArray<string>;
  readonly reaches: ReadonlyArray<string>;
  readonly absent: ReadonlyArray<string>;
  readonly add: ReadonlyArray<string>;
  readonly delete: ReadonlyArray<string>;
  readonly contacts: ReadonlyArray<readonly [string, string]>;
  readonly observe: ReadonlyArray<string>;
  readonly controls: ReadonlyArray<string>;
  readonly termination: ReadonlyArray<string>;
  readonly failure_evidence: ReadonlyArray<string>;
  readonly free_hands: number;
};

export type Contact = {
  readonly pair: readonly [string, string];
  readonly point: readonly [number, number, number];
  readonly normal: readonly [number, number, number];
  readonly force: readonly [number, number, number];
  readonly torque: readonly [number, number, number];
};

export type Design = {
  readonly id: string;
  readonly edits_m: ReadonlyArray<readonly [string, number | string]>;
};

export type Event = {
  readonly schema: "human-sim.event.v1";
  readonly run_id: string;
  readonly offset: number;
  readonly kind: string;
  readonly payload: Readonly<Record<string, string | number | boolean>>;
};

export type Experiment = {
  readonly schema: "human-sim.experiment.v1";
  readonly id: string;
  readonly mode: "synthetic_study" | "measured_individual" | "population_study";
  readonly units: "si";
  readonly seed: number;
  readonly scene: string;
  readonly roundtrip: string;
  readonly bindings: ReadonlyArray<string>;
  readonly additional_bindings?: ReadonlyArray<string>;
  readonly population: Population;
  readonly policies: ReadonlyArray<Policy>;
  readonly diagnostics: ReadonlyArray<string>;
  readonly initial: ReadonlyArray<string>;
  readonly actions: ReadonlyArray<Action>;
  readonly goals: ReadonlyArray<string>;
  readonly invariants: ReadonlyArray<string>;
  readonly designs: ReadonlyArray<Design>;
  readonly edit_semantics: "delta_from_base";
  readonly search: Search;
  readonly requires_registry: ReadonlyArray<string>;
  readonly if_missing: "report_unresolved";
  readonly outputs: ReadonlyArray<string>;
};

export type Fixture = {
  readonly schema: "human-sim.fixture.v1";
  readonly units: "mm";
  readonly frame: "x_right_y_up_z_toward_user";
  readonly source: "analytic_fixture";
  readonly body: Body;
  readonly policy: FixturePolicy;
  readonly fixed_boxes: ReadonlyArray<Box>;
  readonly shelf: Box;
  readonly wrist: readonly [number, number, number];
  readonly mark: readonly [number, number, number];
  readonly variants: ReadonlyArray<Variant>;
};

export type FixturePolicy = {
  readonly id: string;
  readonly wrist_tolerance: number;
  readonly elbow_flexion_deg: readonly [number, number];
  readonly min_clearance: number;
  readonly stance: "fixed";
};

export type Human = {
  readonly schema: "human-sim.human.v1";
  readonly id: string;
  readonly coefficients: ReadonlyArray<number>;
  readonly skeleton: string;
  readonly surface: string;
  readonly frames: Readonly<Record<string, Transform>>;
  readonly landmarks: Readonly<Record<string, readonly [number, number, number]>>;
  readonly masses: Readonly<Record<string, number>> | null;
  readonly inertia: Readonly<Record<string, readonly [readonly [number, number, number], readonly [number, number, number], readonly [number, number, number]]>> | null;
  readonly envelopes: Readonly<Record<string, readonly [number, number]>> | null;
  readonly strength_curves: Readonly<Record<string, ReadonlyArray<readonly [number, number]>>> | null;
  readonly device: string | null;
  readonly strategies: ReadonlyArray<string>;
  readonly provenance: Readonly<Record<string, string>>;
};

export type Joint = {
  readonly schema: "human-sim.joint.v1";
  readonly id: string;
  readonly parent: string;
  readonly child: string;
  readonly kind?: "revolute" | "prismatic";
  readonly pivot: readonly [number, number, number];
  readonly axis: readonly [number, number, number];
  readonly limits: readonly [number, number];
  readonly initial: number;
  readonly damping: number | null;
  readonly friction: number | null;
  readonly drive: Readonly<Record<string, string | number | boolean>> | null;
  readonly latch: Readonly<Record<string, string | number | boolean>> | null;
  readonly contact_sites: Readonly<Record<string, readonly [number, number, number]>>;
};

export type Node = {
  readonly id: string;
  readonly parent: string | null;
  readonly local: Transform;
  readonly render: ReadonlyArray<string>;
  readonly collision: ReadonlyArray<string>;
  readonly material: string | null;
  readonly roles: ReadonlyArray<string>;
  readonly provenance: string;
  readonly uncertainty_m: number | null;
  readonly parameters: Readonly<Record<string, string | number | boolean>>;
  readonly dependencies: ReadonlyArray<string>;
  readonly sites?: Readonly<Record<string, readonly [number, number, number]>>;
  readonly parameter_bounds?: Readonly<Record<string, readonly [number, number]>>;
  readonly parameter_units?: Readonly<Record<string, string>>;
  readonly parameter_increments?: Readonly<Record<string, number>>;
  readonly parameter_choices?: Readonly<Record<string, ReadonlyArray<string>>>;
};

export type Outcome = {
  readonly schema: "human-sim.outcome.v1";
  readonly trial_key: string;
  readonly trial: Trial;
  readonly effort?: number | null;
  readonly task_time_s?: number | null;
  readonly status: "pass" | "fail" | "unknown" | "error";
  readonly attempts: ReadonlyArray<Attempt>;
  readonly witness: string | null;
  readonly certificate: string | null;
  readonly evidence_sha256?: string | null;
  readonly reasons: ReadonlyArray<string>;
  readonly checks: ReadonlyArray<Check>;
  readonly elapsed_s: number | null;
  readonly resources: Readonly<Record<string, number>>;
  readonly validation: string | null;
};

export type Patch = {
  readonly schema: "human-sim.patch.v1";
  readonly edit_semantics?: "absolute";
  readonly base_digest: string;
  readonly edits: Readonly<Record<string, string | number | boolean>>;
  readonly impacted_ids: ReadonlyArray<string>;
  readonly constraints: ReadonlyArray<string>;
  readonly paired_outcomes: ReadonlyArray<readonly [string, string]>;
  readonly evidence: ReadonlyArray<string>;
  readonly reverse_edits: Readonly<Record<string, string | number | boolean>>;
  readonly reimport_digest: string | null;
  readonly unapplied?: ReadonlyArray<string>;
  readonly candidate_digest?: string | null;
  readonly constraint_statuses?: Readonly<Record<string, "pass" | "fail" | "unknown">>;
};

export type Policy = {
  readonly id: string;
  readonly strategies: ReadonlyArray<string>;
  readonly device?: string | null;
  readonly transfer?: boolean;
};

export type Population = {
  readonly generator: string;
  readonly identities: number;
  readonly pair_across_designs: boolean;
  readonly weighting: string;
  readonly holdout_identities?: number | null;
  readonly holdout_seed: number;
};

export type Sample = {
  readonly t: number;
  readonly roots: Readonly<Record<string, Transform>>;
  readonly joints?: Readonly<Record<string, ReadonlyArray<number>>>;
  readonly velocities?: Readonly<Record<string, ReadonlyArray<number>>>;
  readonly objects?: Readonly<Record<string, Transform>>;
  readonly devices?: Readonly<Record<string, Transform>>;
  readonly contacts?: ReadonlyArray<Contact>;
  readonly landmarks?: Readonly<Record<string, readonly [number, number, number]>>;
  readonly gaze?: Readonly<Record<string, readonly [number, number, number]>>;
  readonly predicates?: ReadonlyArray<string>;
  readonly controls?: Readonly<Record<string, ReadonlyArray<number>>>;
};

export type Scene = {
  readonly schema: "human-sim.scene.v1";
  readonly units: "si";
  readonly source_frame: string;
  readonly scale: number;
  readonly origin_shift: readonly [number, number, number];
  readonly inverse: Transform;
  readonly nodes: ReadonlyArray<Node>;
  readonly joints: ReadonlyArray<Joint>;
  readonly assets?: Readonly<Record<string, Shape>>;
};

export type Search = {
  readonly variables: ReadonlyArray<string>;
  readonly constraints: ReadonlyArray<string>;
  readonly primary: string;
  readonly secondary: ReadonlyArray<string>;
  readonly max_group_loss?: number;
};

export type Shape = {
  readonly kind: "box" | "cylinder" | "mesh";
  readonly transform?: ReadonlyArray<number>;
  readonly size?: readonly [number, number, number] | null;
  readonly radius?: number | null;
  readonly height?: number | null;
  readonly vertices?: ReadonlyArray<readonly [number, number, number]>;
  readonly triangles?: ReadonlyArray<readonly [number, number, number]>;
  readonly error?: number;
};

export type Task = {
  readonly schema: "human-sim.task.v1";
  readonly id: string;
  readonly actors: ReadonlyArray<string>;
  readonly initial: ReadonlyArray<string>;
  readonly goals: ReadonlyArray<string>;
  readonly hands?: Readonly<Record<string, number>>;
  readonly steps?: ReadonlyArray<CompiledStep>;
  readonly invariants?: ReadonlyArray<string>;
  readonly gates?: ReadonlyArray<readonly [string, string]>;
  readonly tolerance_units?: Readonly<Record<string, string>>;
  readonly predecessors: Readonly<Record<string, ReadonlyArray<string>>>;
  readonly alternatives: ReadonlyArray<ReadonlyArray<string>>;
  readonly allowed_contacts: ReadonlyArray<readonly [string, string]>;
  readonly loads: Readonly<Record<string, number>>;
  readonly observations: ReadonlyArray<string>;
  readonly tolerances: Readonly<Record<string, number>>;
  readonly timeout_s: number;
  readonly scoring: string;
};

export type Trajectory = {
  readonly schema: "human-sim.trajectory.v1";
  readonly trial_key: string;
  readonly samples: ReadonlyArray<Sample>;
};

export type Transform = {
  readonly translation: readonly [number, number, number];
  readonly rotation: readonly [number, number, number, number];
};

export type Trial = {
  readonly schema?: "human-sim.trial.v1";
  readonly input_digest: string;
  readonly scene: string;
  readonly scene_revision: string | null;
  readonly base_scene_revision: string | null;
  readonly design: string;
  readonly edits: Readonly<Record<string, number | string>>;
  readonly task: string;
  readonly humans: ReadonlyArray<string>;
  readonly policy: string;
  readonly cohort: "search" | "holdout" | "fixture" | "synthetic_motion";
  readonly draw: number;
  readonly weight: number;
  readonly cluster: string;
  readonly groups: ReadonlyArray<string>;
  readonly nuisance: "nominal" | "stance" | "friction" | "load" | "geometry" | null;
  readonly uncertainty_draw: Readonly<Record<string, number>>;
  readonly seeds: Readonly<Record<string, number>>;
  readonly fidelity: string;
  readonly solver_config: Readonly<Record<string, string | number | number | boolean>>;
  readonly validation_scope: string;
  readonly asset_hashes: AssetHashes;
  readonly trial_key: string;
};

export type Variant = {
  readonly id: string;
  readonly dy: number;
  readonly target_dz: number;
  readonly extra_boxes?: ReadonlyArray<Box>;
};

export type WireRecord = Experiment | Fixture | Scene | Joint | Human | Task | Trial | Trajectory | Check | Outcome | Patch | Event;
