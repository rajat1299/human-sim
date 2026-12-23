"""Boundary of the synthetic translating sphere model."""
from math import isfinite


def finite_number(value):
    return type(value) in (int, float) and isfinite(value)


def vector(v, size=3):
    if not isinstance(v, (list, tuple)) or len(v) != size or not all(map(finite_number, v)):
        raise ValueError("invalid vector")


def _name(value):
    return isinstance(value, str) and bool(value.strip())


def _only(item, fields):
    """A misspelt or unsupported constraint must not be silently dropped."""
    if extra := sorted(set(item) - set(fields.split())):
        raise ValueError(f"unsupported fields {extra}")


def stop_radius(trial, actor):
    """Where a walking actor stops: inside the goal radius by the position uncertainty."""
    return max(0., actor.get("goal_radius_m", 0.) - trial.get("uncertainty_m", 0.))


def validate_trial(trial):
    def number(x, positive=False):
        if not finite_number(x) or x < 0 or (positive and x == 0):
            raise ValueError("invalid magnitude")

    if not isinstance(trial, dict) or not isinstance(trial["actors"], list):
        raise ValueError("invalid trial")
    _only(trial, "id actors deadline_s uncertainty_m budget waits_s boxes doors")
    for actor in trial["actors"]:
        _only(actor, "id start goal radius_m speed_m_s goal_radius_m fixed routes parts")
        for part in actor.get("parts", []):
            _only(part, "id offset_m radius_m")
    for box in trial.get("boxes", []):
        _only(box, "id min max velocity_m_s")
    for door in trial.get("doors", []):
        _only(door, "id pivot_m width_m height_m thickness_m initial_rad omega_rad_s")
    number(trial["deadline_s"], True)
    number(trial.get("uncertainty_m", 0))
    if not trial["actors"] or not _name(trial["id"]):
        raise ValueError("missing actors or trial id")
    if type(trial.get("budget", 64)) is not int or trial.get("budget", 64) < 0:
        raise ValueError("invalid budget")
    for wait in trial.get("waits_s", []):
        number(wait)
    names = set()
    for item in [*trial["actors"], *trial.get("boxes", []), *trial.get("doors", [])]:
        if not isinstance(item, dict) or not _name(item["id"]) or item["id"] in names:
            raise ValueError("duplicate or empty id")
        names.add(item["id"])
    for actor in trial["actors"]:
        if type(actor.get("fixed", False)) is not bool:
            raise ValueError("fixed must be a boolean")
        vector(actor["start"])
        vector(actor["goal"])
        number(actor["radius_m"], True)
        number(actor["speed_m_s"], True)
        number(actor.get("goal_radius_m", 0))
        for route in actor.get("routes", []):
            for waypoint in route:
                vector(waypoint)
        for part in actor.get("parts", []):
            if not isinstance(part, dict) or not _name(part["id"]):
                raise ValueError("invalid part id")
            qualified = actor["id"] + "/" + part["id"]
            if qualified in names:
                raise ValueError("duplicate part id")
            names.add(qualified)
            vector(part["offset_m"])
            number(part["radius_m"], True)
    for box in trial.get("boxes", []):
        vector(box["min"])
        vector(box["max"])
        if any(x >= y for x, y in zip(box["min"], box["max"])):
            raise ValueError("invalid box")
        if "velocity_m_s" in box:
            vector(box["velocity_m_s"])
    for door in trial.get("doors", []):
        vector(door["pivot_m"])
        number(door["width_m"], True)
        number(door["height_m"], True)
        number(door["thickness_m"], True)
        if not finite_number(door["omega_rad_s"]) or not finite_number(door["initial_rad"]):
            raise ValueError("invalid door motion")
