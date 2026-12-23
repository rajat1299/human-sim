import pytest

from engine.physics import capacity, check_contact, fatigue, fill, grasp, replay_dynamics


def replay(model, samples, dt=.01, tol=.01):
    return replay_dynamics(model, samples, timestep_s=dt, position_tolerance=tol,
                           velocity_tolerance=1e-6)


def test_control_replay_and_tampering():
    mj = pytest.importorskip("mujoco")
    model = mj.MjModel.from_xml_string("""
    <mujoco>
      <worldbody><body>
        <joint type="slide" axis="1 0 0" name="x"/>
        <geom type="sphere" size=".1" mass="2"/>
      </body></worldbody>
      <actuator><motor joint="x"/></actuator>
    </mujoco>""")
    initial_dt = model.opt.timestep
    samples = [dict(t=0, qpos=[0], qvel=[0], ctrl=[2]),
               dict(t=1, qpos=[.5], qvel=[1], ctrl=[0])]
    out = replay(model, samples)
    assert out["status"] == "pass"
    assert model.opt.timestep == initial_dt
    assert out["fine"]["peak_position_error"] < out["coarse"]["peak_position_error"]
    assert out["fine"]["samples"][-1]["mechanical_energy_j"] == pytest.approx(1.)
    assert replay(model, samples, tol=1e-5)["status"] == "unknown"
    samples[0]["ctrl"] = [0]
    assert replay(model, samples)["status"] == "fail"
    samples[0]["ctrl"] = [float("nan")]
    assert replay(model, samples)["status"] == "error"


def test_floating_body_under_gravity():
    mj = pytest.importorskip("mujoco")
    model = mj.MjModel.from_xml_string("""
    <mujoco><worldbody><body><freejoint/>
    <geom type="sphere" size=".1" mass="2"/>
    </body></worldbody></mujoco>""")
    samples = [dict(t=t, qpos=[0, 0, 1 - 4.905*t*t, 1, 0, 0, 0],
                    qvel=[0, 0, -9.81*t, 0, 0, 0], ctrl=[]) for t in (0, .1, .2)]
    out = replay(model, samples, dt=.001)
    assert out["status"] == "pass"
    assert out["fine"]["peak_balance_residual"] < 1e-8
    samples[-1]["qpos"][3] = 2
    assert replay(model, samples)["status"] == "error"


def test_unknown_inputs_and_capacity_boundary():
    assert replay(None, [])["status"] == "unknown"
    assert capacity(12, None)["status"] == "unknown"
    assert capacity(-12, 13, 2)["status"] == "unknown"
    assert capacity(-12, 11)["status"] == "fail"
    assert capacity(-12, 12)["status"] == "pass"
    assert fatigue([(1, 1)], None)["status"] == "unknown"
    assert check_contact(1, [0, 0], None, 0, .001)["status"] == "unknown"


def test_grip_torque_friction_and_slip():
    contacts = [dict(point_m=[x * .05, 0, 0], force_n=[-10*x, 4, 0],
                     inward_normal=[-x, 0, 0], friction=.5, slip_m_s=0) for x in [-1, 1]]
    params = dict(external_force_n=[0, -8, 0], external_moment_nm=[0, 0, 0],
                  force_tolerance_n=.01, moment_tolerance_nm=.01, slip_limit_m_s=.001)
    assert grasp(contacts, **params)["status"] == "pass"
    for change in [dict(friction=.3), dict(slip_m_s=.02), dict(point_m=[-.1, 0, 0])]:
        assert grasp([dict(contacts[0], **change), contacts[1]], **params)["status"] == "fail"


def test_fill_mass_and_spill_screen():
    interval = dict(duration_s=2, flow_m3_s=.0001, opening_radius_m=.03,
                    offset_m=.01, max_tilt_rad=.1)
    params = dict(requested_m3=.0002, capacity_m3=.0003, dry_mass_kg=.15,
                  density_kg_m3=1000, tilt_limit_rad=.2)
    result = fill([interval], **params)
    assert result["status"] == "pass"
    assert result["history"][-1]["mass_kg"] == pytest.approx(.35)
    assert fill([dict(interval, offset_m=.04)], **params)["status"] == "fail"
    assert fill([dict(interval, max_tilt_rad=.3)], **params)["reason"] == "tilt_limit"
    assert fill([interval, interval], **params)["reason"] == "overflow"


def test_rest_reduces_modeled_fatigue():
    out = fatigue([(2, 1), (2, 1), (2, 0)],
                  dict(source="synthetic", fatigue_per_s=.1, recovery_per_s=.2))
    a, b, c = out["fatigue"]
    assert a < b and c < b and out["comfort"] is None


def test_filter_actuator_requires_all_activation_samples():
    mj = pytest.importorskip("mujoco")
    model = mj.MjModel.from_xml_string("""
    <mujoco>
      <worldbody><body>
        <joint type="slide" axis="1 0 0" name="x"/>
        <geom type="sphere" size=".1" mass="2"/>
      </body></worldbody>
      <actuator><general joint="x" dyntype="filter" dynprm=".1"/></actuator>
    </mujoco>""")
    samples = [dict(t=t, qpos=[0], qvel=[0], ctrl=[0], act=[0]) for t in (0, .1, .2)]
    assert replay(model, samples)["status"] == "pass"
    samples[1]["act"] = [.1]
    result = replay(model, samples)
    assert result["status"] == "fail"
    assert result["fine"]["peak_activation_error"] == pytest.approx(.1)
    samples[1]["act"] = [0]
    samples[-1]["act"] = [float("nan")]
    assert replay(model, samples)["status"] == "error"
    del samples[-1]["act"]
    assert replay(model, samples)["status"] == "error"


def test_friction_cone_carries_both_force_uncertainties():
    result = check_contact(10, [4.89, 0], .5, 0, .001, force_uncertainty_n=.1)
    assert result["status"] == "unknown"


def test_liquid_that_misses_the_vessel_is_not_a_pass():
    spill = dict(duration_s=10, flow_m3_s=1e-3, offset_m=5, opening_radius_m=.03, max_tilt_rad=0)
    pour = dict(spill, duration_s=1, flow_m3_s=2e-4, offset_m=0)
    result = fill([spill, pour], requested_m3=2e-4, capacity_m3=3e-4, dry_mass_kg=.2,
                  density_kg_m3=1000, tilt_limit_rad=.1, tolerance_m3=1e-5)
    assert result["status"] == "fail" and result["reason"] == "missed_vessel"


def test_recorded_controls_beyond_the_actuator_limit_fail():
    mj = pytest.importorskip("mujoco")
    model = mj.MjModel.from_xml_string(
        '<mujoco><option gravity="0 0 0"/><worldbody><body><joint name="j" type="slide"/>'
        '<geom size=".1" mass="1"/></body></worldbody><actuator>'
        '<motor joint="j" ctrlrange="-2 2"/></actuator></mujoco>')
    samples = [dict(t=0, qpos=[0.], qvel=[0.], ctrl=[1e6]), dict(t=.1, qpos=[0.], qvel=[0.], ctrl=[0.])]
    result = replay_dynamics(model, samples, timestep_s=.01, position_tolerance=10,
                             velocity_tolerance=10)
    assert result["status"] == "fail" and result["reason"] == "control_limit"


def test_recorded_muscle_activation_beyond_one_fails():
    mj = pytest.importorskip("mujoco")
    model = mj.MjModel.from_xml_string(
        '<mujoco><worldbody><body><joint name="j" type="slide" range="-1 1"/>'
        '<geom size=".1" mass="1"/></body></worldbody>'
        '<actuator><muscle joint="j" lengthrange="-1 1"/></actuator></mujoco>')
    samples = [dict(t=0, qpos=[0.], qvel=[0.], act=[0.], ctrl=[1e6]),
               dict(t=.1, qpos=[0.], qvel=[0.], act=[0.], ctrl=[0.])]
    result = replay_dynamics(model, samples, timestep_s=.01, position_tolerance=10,
                             velocity_tolerance=10)
    assert result["reason"] == "control_limit"


@pytest.mark.parametrize("ctrl,act", [(5., 0.), (1., 50.)])
def test_muscle_controls_and_activations_stay_in_zero_to_one(ctrl, act):
    mj = pytest.importorskip("mujoco")
    model = mj.MjModel.from_xml_string(
        '<mujoco><worldbody><body><joint name="j" type="slide" range="-1 1"/>'
        '<geom size=".1" mass="1"/></body></worldbody>'
        '<actuator><muscle joint="j" lengthrange="-1 1" ctrlrange="0 5"/></actuator></mujoco>')
    samples = [dict(t=0, qpos=[0.], qvel=[0.], act=[act], ctrl=[ctrl]),
               dict(t=.1, qpos=[0.], qvel=[0.], act=[0.], ctrl=[0.])]
    result = replay_dynamics(model, samples, timestep_s=.01, position_tolerance=10,
                             velocity_tolerance=10)
    assert result["reason"] == "control_limit"
