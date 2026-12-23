from typing import Annotated, Literal

import numpy as np
from pydantic import Field, NonNegativeFloat, PositiveFloat, model_validator

from .inputs import Record, Vec3

Matrix = Annotated[tuple[float, ...], Field(min_length=16, max_length=16)]  # row-major 4x4
IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
ROTATION_TOLERANCE = 1e-6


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


class Shape(Record):
    """One solid or surface. Collision, visuals and the spatial index all derive from it."""
    kind: Literal["box", "cylinder", "mesh"]
    transform: Matrix = IDENTITY  # in the owning node's frame
    size: tuple[PositiveFloat, PositiveFloat, PositiveFloat] | None = None
    radius: PositiveFloat | None = None
    height: PositiveFloat | None = None  # cylinder axis is local y
    vertices: tuple[Vec3, ...] = ()
    triangles: tuple[tuple[int, int, int], ...] = ()
    error: NonNegativeFloat = 0.0  # bound on distance between this proxy and the real surface

    @model_validator(mode="after")
    def complete(self):
        check_rigid(np.asarray(self.transform).reshape(4, 4))
        if self.kind == "box" and self.size is None:
            raise ValueError("box needs size")
        if self.kind == "cylinder" and (self.radius is None or self.height is None):
            raise ValueError("cylinder needs radius and height")
        if self.kind == "mesh":
            if not self.triangles:
                raise ValueError("mesh needs triangles")
            if any(not 0 <= i < len(self.vertices) for tri in self.triangles for i in tri):
                raise ValueError("triangle index out of range")
        return self
