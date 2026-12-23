"""Offline GNM v4 body geometry. Source pose controls are bone-local radians."""
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

import numpy as np

REVISION = "69a73d4e70c0daacdb2af9e71cc8e52260868781"
WEIGHTS = "262c7a3ff1a3b28926b3b251324a58c465eace7a8d1950c9da28f41db3556353"
WORLD = np.diag([-1., 1., -1.])


@dataclass(frozen=True)
class Cohort:
    seed: int
    latents: np.ndarray
    coefficients: np.ndarray
    revision: str = REVISION
    digest: str = WEIGHTS

    def save(self, path):
        with Path(path).open("xb") as stream:
            np.savez_compressed(stream, seed=self.seed, latents=self.latents,
                                coefficients=self.coefficients, revision=self.revision,
                                digest=self.digest)

    @classmethod
    def read(cls, path):
        with np.load(path, allow_pickle=False) as data:
            if str(data["digest"]) != WEIGHTS or str(data["revision"]) != REVISION:
                raise ValueError("incompatible GNM cohort")
            return cls(int(data["seed"]), data["latents"], data["coefficients"])


@dataclass(frozen=True)
class Pose:
    landmarks: dict[str, np.ndarray]
    frames: dict[str, np.ndarray]
    vertices: np.ndarray | None


class BodyModel:
    @classmethod
    def load(cls, path):
        path = Path(path).resolve()
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != WEIGHTS:
                raise ValueError("unexpected GNM v4 body digest")
        from gnm.shape import gnm_numpy, gnm_utils

        rig = gnm_numpy.GNM.from_custom_file(str(path))
        regions = gnm_utils.region_to_component_indices_map(gnm_utils.BasisType.IDENTITY, rig)
        return cls(rig, regions)

    def __init__(self, rig, regions):
        self.rig = rig
        self.regions = regions
        self.indices = {name: i for i, name in enumerate(rig.joint_names)}
        if str(rig.rotation_frame) != "bone_aligned":
            raise ValueError("unexpected pose frame")
        rest = self.bind(np.zeros(rig.identity_dim))
        if not (rest["right_arm"][0] > 0 > rest["left_arm"][0] and
                rest["right_toe_base"][2] < rest["right_foot"][2] and
                1 < rest["head"][1] < 2):
            raise ValueError("unexpected GNM source axes or scale")

    def sample(self, count, seed):
        if count < 1:
            raise ValueError("empty cohort")
        skeletal, body = np.random.SeedSequence(seed).spawn(2)
        indices = self.regions["skel"]
        latent = np.random.default_rng(skeletal).standard_normal((count, len(indices))).astype(np.float32)
        coefficients = np.zeros((count, self.rig.identity_dim), dtype=np.float32)
        coefficients[:, indices] = latent @ self.rig.skeletal_pca_mapping
        residuals = self.regions["body"]
        coefficients[:, residuals] = np.random.default_rng(body).standard_normal((count, len(residuals)))
        return Cohort(seed, latent, coefficients)

    def _identity(self, coefficients):
        identity = np.asarray(coefficients, dtype=np.float32)
        if identity.shape[-1:] != (self.rig.identity_dim,) or not np.isfinite(identity).all():
            raise ValueError("invalid GNM identity")
        if (identity[..., self.regions["skel"]] <= -1).any():
            raise ValueError("collapsed skeletal segment")
        return identity

    def _landmarks(self, points):
        result = {name: points[..., i, :] for name, i in self.indices.items()}
        result["eye_midpoint"] = (result["left_eye"] + result["right_eye"]) / 2
        return result

    def bind(self, coefficients):
        return self._landmarks(self.rig.joint_positions_bind_pose(self._identity(coefficients)) @ WORLD)

    def pose(self, coefficients, rotations=None, translation=(0, 0, 0), *, surface=False):
        identity = self._identity(coefficients)
        if identity.ndim != 1:
            raise ValueError("pose expects one identity")
        angles = np.zeros((self.rig.num_joints, 3), dtype=np.float32)
        for name, value in (rotations or {}).items():
            if name not in self.indices or np.shape(value) != (3,):
                raise ValueError("expected named control and xyz axis-angle")
            angles[self.indices[name]] = value
        shift = (np.asarray(translation) @ WORLD).astype(np.float32)
        if shift.shape != (3,) or not np.isfinite(shift).all() or not np.isfinite(angles).all():
            raise ValueError("invalid pose")
        transforms = self.rig.get_posed_joint_transforms(identity, angles, shift)
        centers = self._landmarks(transforms[:, :3, 3] @ WORLD)
        frames = {name: WORLD @ transforms[i, :3, :3] for name, i in self.indices.items()}
        vertices = None
        if surface:
            vertices = self.rig(identity=identity, rotations=angles, translation=shift) @ WORLD
        return Pose(centers, frames, vertices)

    def fit_landmarks(self, measurements, *, ridge=1e-6):
        """Regularized skeletal latent fit to registered, metric bind landmarks."""
        if not measurements or not np.isfinite(ridge) or ridge < 0:
            raise ValueError("invalid landmark fit")
        dimension = len(self.regions["skel"])
        basis = np.zeros((dimension + 1, self.rig.identity_dim), dtype=np.float32)
        basis[1:, self.regions["skel"]] = self.rig.skeletal_pca_mapping
        points = self.bind(basis)
        design = np.concatenate([points[name] for name in measurements], axis=1)
        target = np.asarray(list(measurements.values()), dtype=float)
        if target.shape != (len(measurements), 3) or not np.isfinite(target).all():
            raise ValueError("invalid landmark coordinates")
        matrix = np.vstack([(design[1:] - design[0]).T, np.sqrt(ridge) * np.eye(dimension)])
        rhs = np.r_[target.ravel() - design[0], np.zeros(dimension)]
        latent = np.linalg.lstsq(matrix, rhs, rcond=None)[0]
        identity = self._identity(latent @ basis[1:])
        fitted = self.bind(identity)
        residuals = {name: float(np.linalg.norm(fitted[name] - measurements[name]))
                     for name in measurements}
        return identity, residuals
