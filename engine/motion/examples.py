"""Constructed SI proxy cases. No empirical inputs or calibrated capabilities."""
from math import pi


def scenarios():
    def person(name, x0, x1, z=0., **overrides):
        return dict(id=name, start=[x0, .8, z], goal=[x1, .8, z],
                    radius_m=.19, speed_m_s=1., **overrides)

    def case(name, actors, **kwargs):
        return name, dict(id=name, actors=actors, deadline_s=5., **kwargs)

    panel = dict(id="panel", min=[-.005, 0, -.5], max=[.005, 2, .5])
    door = dict(id="door", pivot_m=[0., 0., 0.], width_m=1., height_m=2.,
                thickness_m=.04, initial_rad=0., omega_rad_s=pi / 2)
    chair = [dict(id="footrest", offset_m=[.48, -.6, 0], radius_m=.12)]
    reach = person("shoulder", 0, .8, goal_radius_m=.65)
    aisle = [person("east", -1, 1), person("west", 1, -1)]
    bay = [[[-.45, .8, .8], [.45, .8, .8]]]
    return dict([
        case("fixed", [dict(reach, fixed=True)]),
        case("step", [reach]),
        case("blocked", [person("worker", -1, 1)], boxes=[panel]),
        case("workstation", [person("worker", -1, 1, routes=bay)], boxes=[panel]),
        case("door", [person("worker", -1, 1, .7)], doors=[door], waits_s=[0.]),
        case("chair", [person("chair", -1, .1, parts=chair)],
             boxes=[dict(id="curb", min=[.45, 0, -.4], max=[.55, .3, .4])]),
        case("deadlock", aisle),
        case("aisle", [dict(aisle[0], routes=bay), aisle[1]]),
        case("yield", [person("worker", -1, 1)], boxes=[
            dict(id="cart", min=[-.1, 0, -1.1], max=[.1, 1, -.9], velocity_m_s=[0., 0., 1.])])
    ])
