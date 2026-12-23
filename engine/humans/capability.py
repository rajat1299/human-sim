from dataclasses import dataclass
from math import cos, isfinite, sin


@dataclass(frozen=True)
class Capacity:
    limit: float
    uncertainty: float
    units: str
    source: str
    domain: str

    def __post_init__(self):
        if (not all(isfinite(x) and x >= 0 for x in (self.limit, self.uncertainty))
                or not all(x.strip() for x in (self.units, self.source, self.domain))):
            raise ValueError("invalid capacity or provenance")


def capacity_status(profile, name, demand, units, domain):
    if not isfinite(demand) or demand < 0:
        raise ValueError("invalid demand")
    capacity = profile.get(name)
    if capacity is None or (units, domain) != (capacity.units, capacity.domain):
        return "unknown"
    margin = capacity.limit - demand
    if margin >= capacity.uncertainty:
        return "pass"
    return "fail" if margin < -capacity.uncertainty else "unknown"


@dataclass(frozen=True)
class Chair:
    drive: str
    width_m: float
    depth_m: float
    footrest_extension_m: float
    wheel_radius_m: float
    track_m: float

    def __post_init__(self):
        if self.drive not in ("powered", "manual"):
            raise ValueError("unknown drive")
        if (not all(isfinite(v) and v > 0 for v in
                    (self.width_m, self.depth_m, self.wheel_radius_m, self.track_m))
                or not isfinite(self.footrest_extension_m) or self.footrest_extension_m < 0):
            raise ValueError("invalid chair dimensions")

    def footprint(self, yaw):
        depth = self.depth_m + self.footrest_extension_m
        c, s = abs(cos(yaw)), abs(sin(yaw))
        return self.width_m * c + depth * s, depth * c + self.width_m * s

    def motion_status(self, forward_m, lateral_m, turn_rad, wheel_angles, *,
                      brakes, seated, transfer_allowed, handrim_contact, tolerance_m):
        left, right = wheel_angles
        if not all(map(isfinite, (forward_m, lateral_m, turn_rad, left, right, tolerance_m))) or tolerance_m < 0:
            raise ValueError("invalid motion")
        if not seated and not transfer_allowed:
            return "fail"
        moving = max(abs(left), abs(right)) * self.wheel_radius_m > tolerance_m
        if moving and (brakes or (self.drive == "manual" and not handrim_contact)):
            return "fail"
        expected_left = forward_m - turn_rad * self.track_m / 2
        expected_right = forward_m + turn_rad * self.track_m / 2
        residual = max(abs(lateral_m), abs(left * self.wheel_radius_m - expected_left),
                       abs(right * self.wheel_radius_m - expected_right))
        return "pass" if residual <= tolerance_m else "fail"
