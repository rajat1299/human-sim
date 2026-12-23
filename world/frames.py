"""Canonical frame math: right-handed, x right, y up, z toward the observer; metres; float64.

Matrices map local column vectors into the parent frame and serialize row-major.
Quaternions are xyzw.
"""
from typing import Annotated

import numpy as np
from pydantic import Field

from contracts import Transform

Matrix = Annotated[tuple[float, ...], Field(min_length=16, max_length=16)]  # row-major 4x4
IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
# Proper rotation taking a z-up right-handed frame (IFC) to the canonical y-up frame.
Z_UP_TO_Y_UP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float)
ROTATION_TOLERANCE = 1e-6


def mat(flat):
    return np.array(flat, float).reshape(4, 4)


def flat(matrix):
    return tuple(float(v) for v in np.asarray(matrix, float).reshape(16))


def pose(translation=(0, 0, 0), rotation=None):
    out = np.eye(4)
    if rotation is not None:
        out[:3, :3] = rotation
    out[:3, 3] = translation
    return out


def check_rigid(matrix):
    """Reject scale, shear, mirroring, projective rows and nonfinite values."""
    m = np.asarray(matrix, float)
    if not np.isfinite(m).all():
        raise ValueError("nonfinite transform")
    r = m[:3, :3]
    if (not np.allclose(r.T @ r, np.eye(3), atol=ROTATION_TOLERANCE, rtol=0)
            or np.linalg.det(r) < 0
            or not np.array_equal(m[3], [0, 0, 0, 1])):
        raise ValueError("invalid rigid transform")
    return m


def invert(matrix):
    r, t = matrix[:3, :3], matrix[:3, 3]
    return pose(-r.T @ t, r.T)


def apply(matrix, points):
    return np.asarray(points, float) @ matrix[:3, :3].T + matrix[:3, 3]


def axis_angle(axis, angle):
    x, y, z = np.asarray(axis, float) / np.linalg.norm(axis)
    k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + np.sin(angle) * k + (1 - np.cos(angle)) * k @ k


def quat_to_rotation(q):
    q = np.asarray(q, float)
    if not np.isfinite(q).all() or abs(np.linalg.norm(q) - 1) > ROTATION_TOLERANCE:
        raise ValueError("quaternion is not unit length")
    x, y, z, w = q / np.linalg.norm(q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def rotation_log(r):
    """Rotation vector (axis * angle) of a proper rotation."""
    skew = np.array([r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1]])
    sine = float(np.linalg.norm(skew)) / 2
    angle = float(np.arctan2(sine, (np.trace(r) - 1) / 2))
    if sine > 1e-6:
        return skew / (2 * sine) * angle
    if angle < 1:
        return skew / 2
    column = (r + np.eye(3))[:, np.argmax(np.diag(r))]  # half turn
    return column / np.linalg.norm(column) * angle


def rotation_to_quat(r):
    vector = rotation_log(r)
    angle = np.linalg.norm(vector)
    if angle == 0:
        return (0.0, 0.0, 0.0, 1.0)
    q = np.append(vector / angle * np.sin(angle / 2), np.cos(angle / 2))
    return tuple(float(v) for v in q / np.linalg.norm(q))


def to_transform(matrix):
    m = check_rigid(matrix)
    return Transform(translation=tuple(float(v) for v in m[:3, 3]),
                     rotation=rotation_to_quat(m[:3, :3]))


def from_transform(transform):
    return pose(transform.translation, quat_to_rotation(transform.rotation))
