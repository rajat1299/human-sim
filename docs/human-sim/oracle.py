"""independent checks for the authored fixture only. no gnm or general ik."""
from pathlib import Path
import json
from math import hypot, acos, degrees, sqrt

data = json.loads(Path(__file__).with_name("kitchen.json").read_text())
b = data["body"]
_, sy, sz = b["right_shoulder"]
a, c = b["upper_arm"], b["forearm"]
radius = b["capsule_radius"]
expected = {}

for v in data["variants"]:
    dy = v["dy"]
    x, y, z = data["wrist"]
    y += dy
    z += v["target_dz"]
    u, w = y-sy, sz-z
    d = hypot(u, w)
    margin = a+c-d
    assert x == 0 and data["mark"] == data["wrist"]
    assert min(y,b["eye_midpoint"][1]) > data["fixed_boxes"][0]["max"][1]
    # the lowest point on the sight segment over the shelf is at its lip
    ex, ey, ez = b["eye_midpoint"]
    _, top, lip = data["shelf"]["max"]
    assert y > ey and ez > lip > z
    assert ey+(y-ey)*(ez-lip)/(ez-z) > top+dy
    seen = "pass"
    if v.get("extra_boxes"):
        box, = v["extra_boxes"]
        midpoint = [(p+q)/2 for p,q in zip(b["eye_midpoint"],(x,y,z))]
        assert all(lo < p < hi for lo,p,hi in zip(box["min"],midpoint,box["max"]))
        assert box["max"][0] < -radius
        seen = "fail"
    row = dict(outer_margin_mm=round(margin,4), sight=seen)
    if margin < -data["policy"]["wrist_tolerance"]:
        row.update(reach="fail",reason="outside_outer_bound")
    else:
        # high elbow branch in the forward/up plane
        h = (a*a-c*c+d*d)/(2*d)
        k = sqrt(a*a-h*h)
        elbow_y, elbow_z = sy+(h*u+k*w)/d, sz-(h*w-k*u)/d
        flex = degrees(acos((d*d-a*a-c*c)/(2*a*c)))
        lo,hi = data["policy"]["elbow_flexion_deg"]
        assert lo <= flex <= hi
        # sufficient separation by z for upper arm, y for forearm
        assert min(elbow_z,sz)-radius > lip
        assert min(elbow_y,y)-radius > top+dy
        assert min(sy,elbow_y,y)-radius > data["fixed_boxes"][0]["max"][1]
        assert abs(hypot(y-elbow_y,z-elbow_z)-c)<1e-8
        row.update(reach="pass",witness_elbow_mm=[0,round(elbow_y,4),round(elbow_z,4)],
                   flexion_deg=round(flex,4))
    expected[v["id"]] = row

print(json.dumps(expected,indent=2))
