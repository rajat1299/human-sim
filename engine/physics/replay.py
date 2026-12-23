"""MuJoCo replay of open-loop control knots, from the first state only."""
from copy import copy
from math import ceil, isfinite

import numpy as np


def _array(values, size):
    if any(isinstance(x, (bool, np.bool_)) or not isinstance(x, (int, float, np.number))
           for x in values):
        raise ValueError("nonnumeric state")
    v = np.asarray(values, dtype=float)
    if v.shape != (size,) or not np.isfinite(v).all():
        raise ValueError("nonfinite or incorrectly sized state")
    return v


def _peak(vector):
    value = float(np.max(np.abs(vector), initial=0.))
    if not isfinite(value):
        raise ArithmeticError("nonfinite residual")
    return value


def _run(mj, model, samples, timestep, refinement):
    model = copy(model)
    d = mj.MjData(model)
    d.qpos[:] = samples[0]["qpos"]
    d.qvel[:] = samples[0]["qvel"]
    if model.na:
        d.act[:] = _array(samples[0]["act"], model.na)
    position_error = np.empty(model.nv)
    inertial = np.empty(model.nv)
    history = []
    residual, steps = 0., 0
    for start, end in zip(samples, samples[1:]):
        duration = end["t"] - start["t"]
        count = ceil(duration / timestep) * refinement
        model.opt.timestep = duration / count
        d.ctrl[:] = start["ctrl"]
        for _ in range(count):
            mj.mj_step(model, d)
            steps += 1
            mj.mj_forward(model, d)
            if any(w.number for w in d.warning):
                raise ArithmeticError("MuJoCo warning during integration")
            if not all(np.isfinite(x).all() for x in (d.qpos, d.qvel, d.act, d.qacc)):
                raise ArithmeticError("nonfinite simulated state")
            mj.mj_mulM(model, d, inertial, d.qacc)
            balance = (inertial + d.qfrc_bias - d.qfrc_actuator - d.qfrc_passive
                       - d.qfrc_constraint - d.qfrc_applied)
            if not np.isfinite(balance).all():
                raise ArithmeticError("nonfinite inverse balance")
            residual = max(residual, _peak(balance))
        mj.mj_differentiatePos(model, position_error, 1., np.asarray(end["qpos"], dtype=float), d.qpos)
        mj.mj_energyPos(model, d)
        mj.mj_energyVel(model, d)
        if not isfinite(sum(d.energy)) or any(w.number for w in d.warning):
            raise ArithmeticError("invalid energy or simulation warning")
        history.append(dict(t=end["t"], act=d.act.tolist(),
                            activation_error=_peak(d.act - end.get("act", [])), qpos=d.qpos.tolist(), qvel=d.qvel.tolist(),
                            position_error=_peak(position_error),
                            velocity_error=_peak(d.qvel - end["qvel"]),
                            mechanical_energy_j=float(sum(d.energy))))
    return dict(steps=steps, samples=history, peak_balance_residual=residual,
                peak_activation_error=max(s["activation_error"] for s in history),
                peak_position_error=max(s["position_error"] for s in history),
                peak_velocity_error=max(s["velocity_error"] for s in history))


def replay_dynamics(model, samples, *, timestep_s, position_tolerance, velocity_tolerance,
                    balance_tolerance=1e-6, activation_tolerance=1e-6, max_steps=100000):
    """Compare generalized coordinates in metres/radians and speeds in SI.

    Controls are held until the next knot. Supply a compiled, trusted model.
    A pass covers replay agreement and generalized force balance only.
    """
    if model is None:
        return dict(status="unknown", reason="missing_dynamics_model")
    try:
        import mujoco as mj
    except ImportError:
        return dict(status="unknown", reason="missing_mujoco")
    try:
        if (len(samples) < 2 or samples[0]["t"] != 0 or timestep_s <= 0
                or any(x < 0 or not isfinite(x) for x in
                       [timestep_s, position_tolerance, velocity_tolerance, balance_tolerance,
                        activation_tolerance])):
            raise ValueError("invalid times or tolerances")
        if model.nmocap or model.nplugin:
            return dict(status="unknown", reason="unsupported_external_state")
        total = 0
        for i, sample in enumerate(samples):
            for key, size in [("qpos", model.nq), ("qvel", model.nv), ("ctrl", model.nu)]:
                _array(sample[key], size)
            _array(sample.get("act", []), model.na)
            if type(sample["t"]) not in (float, int) or not isfinite(sample["t"]):
                raise ValueError("invalid timestamp")
            q = np.array(sample["qpos"], dtype=float)
            mj.mj_normalizeQuat(model, q)
            if _peak(q - sample["qpos"]) > 1e-9:
                raise ValueError("invalid orientation")
            limited = model.actuator_ctrllimited.astype(bool)
            # muscles take input and hold activation in [0, 1], whatever range is declared
            muscle = model.actuator_dyntype == mj.mjtDyn.mjDYN_MUSCLE
            low, high = np.where(limited, model.actuator_ctrlrange.T, [[-np.inf], [np.inf]])
            low, high = np.where(muscle, np.maximum(low, 0), low), np.where(muscle, np.minimum(high, 1), high)
            ctrl = np.array(sample["ctrl"], dtype=float)
            act = _array(sample.get("act", []), model.na)[model.actuator_actadr[muscle]]
            if (((ctrl < low - 1e-9) | (ctrl > high + 1e-9)).any()
                    or ((act < -1e-9) | (act > 1 + 1e-9)).any()):
                # MuJoCo would clamp silently and reproduce a command the actuator cannot give
                return dict(status="fail", reason="control_limit", t=sample["t"])
            if i:
                duration = sample["t"] - samples[i-1]["t"]
                if duration <= 0 or not isfinite(duration):
                    raise ValueError("invalid time grid")
                total += ceil(duration / timestep_s)
        if 3 * total > max_steps:
            return dict(status="unknown", reason="integration_budget")
        coarse = _run(mj, model, samples, timestep_s, 1)
        fine = _run(mj, model, samples, timestep_s, 2)
        delta = np.empty(model.nv)
        dq, dv, da = 0., 0., 0.
        for a, b in zip(coarse["samples"], fine["samples"]):
            mj.mj_differentiatePos(model, delta, 1., np.array(a["qpos"]), np.array(b["qpos"]))
            dq = max(dq, _peak(delta))
            dv = max(dv, _peak(np.subtract(a["qvel"], b["qvel"])))
            da = max(da, _peak(np.subtract(a["act"], b["act"])))
        if dq > position_tolerance or dv > velocity_tolerance or da > activation_tolerance:
            status, reason = "unknown", "timestep_sensitive"
        elif (fine["peak_position_error"] > position_tolerance
              or fine["peak_velocity_error"] > velocity_tolerance
              or fine["peak_activation_error"] > activation_tolerance
              or fine["peak_balance_residual"] > balance_tolerance):
            status, reason = "fail", "replay_residual"
        else:
            status, reason = "pass", None
        return dict(status=status, reason=reason, scope="mujoco_control_replay",
                    mujoco=mj.__version__, coarse=coarse, fine=fine,
                    refinement_position=dq, refinement_velocity=dv, refinement_activation=da)
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        return dict(status="error", reason=str(exc))
