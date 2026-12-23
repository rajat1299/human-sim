"""Boundary of the synthetic translating sphere model."""
from math import isfinite


def validate_trial(trial):
    def number(x, positive=False):
        if type(x) not in (float, int) or not isfinite(x) or x < 0 or (positive and x == 0):
            raise ValueError("invalid magnitude")

    def vector(v):
        if len(v) != 3 or not all(type(x) in (int, float) and isfinite(x) for x in v):
            raise ValueError("invalid vector")

    number(trial["deadline_s"], True)
    number(trial.get("uncertainty_m", 0))
    if not trial["actors"] or not trial["id"]:
        raise ValueError("missing actors or trial id")
    if type(trial.get("budget", 64)) is not int or trial.get("budget", 64) < 0:
        raise ValueError("invalid budget")
    for wait in trial.get("waits_s", []):
        number(wait)
    names = set()
    for item in [*trial["actors"], *trial.get("boxes", []), *trial.get("doors", [])]:
        if not item["id"] or item["id"] in names:
            raise ValueError("duplicate or empty id")
        names.add(item["id"])
    for actor in trial["actors"]:
        vector(actor["start"])
        vector(actor["goal"])
        number(actor["radius_m"], True)
        number(actor["speed_m_s"], True)
        number(actor.get("goal_radius_m", 0))
        for route in actor.get("routes", []):
            for waypoint in route:
                vector(waypoint)
        for part in actor.get("parts", []):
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
        if not isfinite(door["omega_rad_s"]) or not isfinite(door["initial_rad"]):
            raise ValueError("invalid door motion")
