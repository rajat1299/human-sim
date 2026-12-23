"""Evidence checks on supplied measurements. No default human capabilities."""
from math import exp, hypot, isfinite


def margin(value, uncertainty=0.):
    if not isfinite(value) or not isfinite(uncertainty) or uncertainty < 0:
        raise ValueError("invalid margin or uncertainty")
    if value - uncertainty >= 0:
        return "pass"
    return "fail" if value + uncertainty < 0 else "unknown"


def check_contact(normal_n, tangent_n, friction, slip_m_s, slip_limit_m_s,
                  *, force_uncertainty_n=0.):
    """Unilateral point contact in its local normal/tangent frame."""
    if None in (normal_n, tangent_n, friction, slip_m_s, slip_limit_m_s):
        return dict(status="unknown", reason="missing_contact_evidence")
    if min(friction, slip_limit_m_s, slip_m_s) < 0 or len(tangent_n) != 2:
        raise ValueError("invalid contact inputs")
    cone = friction * normal_n - hypot(*tangent_n)
    slip = slip_limit_m_s - slip_m_s
    # the cone margin moves with both forces, so it carries (1 + friction) times their uncertainty
    statuses = [margin(normal_n, force_uncertainty_n),
                margin(cone, (1 + friction) * force_uncertainty_n),
                margin(slip)]
    return dict(status="fail" if "fail" in statuses else "unknown" if "unknown" in statuses else "pass",
                cone_margin_n=cone, unilateral_margin_n=normal_n, slip_margin_m_s=slip)


def capacity(demand_nm, limit_nm, uncertainty_nm=0.):
    if limit_nm is None or demand_nm is None:
        return dict(status="unknown", reason="missing_capacity_or_demand")
    if limit_nm <= 0:
        raise ValueError("invalid capacity")
    gap = limit_nm - abs(demand_nm)
    return dict(status=margin(gap, uncertainty_nm), margin_nm=gap, ratio=abs(demand_nm) / limit_nm)


def fatigue(intervals, profile):
    """Exact solution of dF/dt = load*k*(1-F) - recovery*(1-load)*F."""
    if not profile or not profile.get("source") or not intervals:
        return dict(status="unknown", reason="missing_fatigue_profile_or_history")
    k, recovery = profile["fatigue_per_s"], profile["recovery_per_s"]
    if not all(isfinite(v) and v >= 0 for v in [k, recovery]):
        raise ValueError("invalid fatigue rates")
    state = 0.
    history = []
    for dt, load in intervals:
        if not 0 <= load <= 1 or not isfinite(dt) or dt <= 0:
            raise ValueError("invalid fatigue interval")
        rate = load * k + (1 - load) * recovery
        if rate:
            equilibrium = load * k / rate
            state = equilibrium + (state - equilibrium) * exp(-rate * dt)
        history.append(state)
    return dict(status="pass", scope="model_integration_only", source=profile["source"],
                fatigue=history, comfort=None)


def fill(intervals, *, requested_m3, capacity_m3, dry_mass_kg, density_kg_m3,
         tilt_limit_rad, tolerance_m3=0.):
    """Integrate piecewise constant flow for a vertical cylindrical vessel.

    Inputs describe intervals over which overlap and tilt bounds hold.
    Report mass and the axial liquid centroid as a fraction of vessel height.
    """
    inputs = [requested_m3, capacity_m3, dry_mass_kg, density_kg_m3, tilt_limit_rad, tolerance_m3]
    if None in inputs or not intervals:
        return dict(status="unknown", reason="missing_fill_evidence")
    if not all(isfinite(v) and v >= 0 for v in inputs) or min(capacity_m3, density_kg_m3) <= 0:
        raise ValueError("invalid fill parameters")
    volume, missed = 0., 0.
    history = []
    for interval in intervals:
        dt, flow = interval["duration_s"], interval["flow_m3_s"]
        offset, radius = interval["offset_m"], interval["opening_radius_m"]
        tilt = interval["max_tilt_rad"]
        if None in (dt, flow, offset, radius, tilt):
            return dict(status="unknown", reason="missing_interval_measurement")
        if not all(isfinite(v) and v >= 0 for v in [dt, flow, offset, radius, tilt]) or dt == 0:
            raise ValueError("invalid flow interval")
        if offset <= radius:
            volume += dt * flow
        else:
            missed += dt * flow
        if volume > capacity_m3 or (volume > 0 and tilt > tilt_limit_rad):
            return dict(status="fail", reason="overflow" if volume > capacity_m3 else "tilt_limit",
                        volume_m3=volume)
        history.append(dict(volume_m3=volume, mass_kg=dry_mass_kg + volume * density_kg_m3,
                            liquid_centroid_fraction=volume / (2 * capacity_m3)))
    if missed > 0:
        return dict(status="fail", reason="missed_vessel", volume_m3=volume, missed_m3=missed)
    return dict(status=margin(tolerance_m3 - abs(volume - requested_m3)),
                scope="cylindrical_fill_and_tilt_screen", history=history,
                missed_m3=missed, volume_m3=volume)


def grasp(contacts, *, external_force_n, external_moment_nm,
          force_tolerance_n, moment_tolerance_nm, slip_limit_m_s):
    """Check a supplied contact wrench witness about the payload origin."""
    import numpy as np

    if not contacts or any(x is None for x in (external_force_n, external_moment_nm,
                                               force_tolerance_n, moment_tolerance_nm,
                                               slip_limit_m_s)):
        return dict(status="unknown", reason="missing_grasp_evidence")
    if min(force_tolerance_n, moment_tolerance_nm) < 0:
        raise ValueError("negative tolerance")

    def vec(x):
        a = np.array(x, dtype=float)
        if a.shape != (3,) or not np.isfinite(a).all():
            raise ValueError("invalid contact vector")
        return a

    force, torque = vec(external_force_n), vec(external_moment_nm)
    evidence = []
    for c in contacts:
        f, n = vec(c["force_n"]), vec(c["inward_normal"])
        if abs(np.linalg.norm(n) - 1) > 1e-9:
            raise ValueError("contact normal must be a unit vector")
        normal = float(f @ n)
        tangent = float(np.linalg.norm(f - normal * n))
        evidence.append(check_contact(normal, [tangent, 0], c.get("friction"),
                                      c.get("slip_m_s"), slip_limit_m_s))
        force += f
        torque += np.cross(vec(c["point_m"]), f)
    f_res, t_res = float(np.linalg.norm(force)), float(np.linalg.norm(torque))
    checks = [margin(force_tolerance_n - f_res), margin(moment_tolerance_nm - t_res),
              *(c["status"] for c in evidence)]
    return dict(status="fail" if "fail" in checks else "unknown" if "unknown" in checks else "pass",
                contacts=evidence, force_residual_n=f_res, moment_residual_nm=t_res,
                scope="supplied_contact_wrench")
