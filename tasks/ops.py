"""Action and invariant catalogue. A new task is data that uses these; a new verb is a
new row. Templates: {actor} {target} {via} {to} {handle} (via, else the scene's handle
for the target, else the target) {station}."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Op:
    pre: tuple = ()
    absent: tuple = ()
    add: tuple = ()
    delete: tuple = ()
    needs: tuple = ()  # step fields that must be set
    optional: tuple = ()  # step fields that may be set; any other is rejected
    hands: int = 0  # free hands the actor needs
    contacts: tuple = ()
    observe: tuple = ()
    controls: tuple = ("root", "joints")
    verified: tuple = ()  # termination conditions beyond the added facts
    failure: tuple = ("collision", "reach", "timeout")
    roles: tuple = ()  # (step field, role the object must have)
    reach: tuple = ()  # fields, "handle" or "station" whose gates, and supports' gates, apply
    takes: bool = False  # lifts the target from where it rests


_WALK = Op(add=("{actor}.at_{target}",), delete=("{actor}.at_*",), controls=("root",),
           failure=("collision", "unreachable", "timeout"))
_HAND = (("{actor}.hand", "{handle}"),)

OPS = {
    "approach": _WALK,
    "navigate": _WALK,
    "open": Op(
        pre=("{target}.closed", "{actor}.at_{handle}"), add=("{target}.open",),
        delete=("{target}.closed",), optional=("via",), hands=1, contacts=_HAND,
        roles=(("target", "openable"),), reach=("target", "handle")),
    "close": Op(
        pre=("{target}.open",), add=("{target}.closed", "{actor}.at_{handle}"),
        delete=("{target}.open", "{actor}.at_*"), optional=("via",), hands=1, contacts=_HAND,
        roles=(("target", "openable"),), reach=("target", "handle")),
    "grasp_and_remove": Op(
        absent=("*.holding_{target}",), add=("{actor}.holding_{target}",),
        delete=("{actor}.at_*", "{target}.on_*", "{target}.stable_on_*", "{target}.at_*"), hands=1,
        contacts=(("{actor}.hand", "{target}"),), observe=("{target}",),
        controls=("root", "joints", "grasp_transform"), verified=("grasp_contact_verified",),
        failure=("collision", "reach", "visibility", "grasp", "timeout"),
        roles=(("target", "graspable"),), reach=("target",), takes=True),
    "transport": Op(
        pre=("{actor}.holding_{target}",), add=("{actor}.at_{to}",), delete=("{actor}.at_*",),
        needs=("to",), contacts=(("{actor}.hand", "{target}"),),
        controls=("root", "joints", "object_pose"), failure=("collision", "drop", "timeout")),
    "fill_and_stop": Op(
        pre=("{actor}.holding_{target}", "{target}.empty", "{via}.off", "{target}.at_{station}"),
        add=("{target}.contains_requested_volume",), delete=("{target}.empty",),
        needs=("via", "volume_m3"), hands=1,
        contacts=(("{actor}.hand", "{target}"), ("{actor}.hand", "{via}")),
        observe=("{target}",), controls=("joints", "object_pose", "faucet_state"),
        verified=("flow_stopped",), failure=("collision", "reach", "spill", "timeout"),
        roles=(("target", "container"), ("via", "water_source")), reach=("via", "station")),
    "place": Op(
        pre=("{actor}.holding_{target}",), add=("{target}.stable_on_{to}", "{actor}.at_{to}"),
        delete=("{actor}.holding_{target}", "{actor}.at_*", "{target}.at_*"), needs=("to",),
        contacts=(("{actor}.hand", "{target}"), ("{target}", "{to}")), observe=("{to}",),
        controls=("root", "joints", "object_pose"), verified=("stable_support_verified",),
        failure=("collision", "reach", "unstable_support", "timeout"),
        roles=(("to", "support"),), reach=("to",)),
    "handoff": Op(
        pre=("{actor}.holding_{target}", "{actor}.at_{via}", "{to}.at_{via}"),
        add=("{to}.holding_{target}",), delete=("{actor}.holding_{target}",),
        needs=("via", "to"), contacts=(("{actor}.hand", "{target}"), ("{to}.hand", "{target}")),
        observe=("{target}",), controls=("joints", "object_pose"),
        verified=("receiver_grasp_verified",), failure=("collision", "reach", "drop", "timeout")),
    "look": Op(
        add=("{target}.seen",), observe=("{target}",), controls=("joints",),
        failure=("visibility", "timeout"), roles=(("target", "display"),), reach=("target",)),
    "use": Op(
        add=("{target}.used", "{actor}.at_{target}"), delete=("{actor}.at_*",), hands=1,
        contacts=(("{actor}.hand", "{target}"),), observe=("{target}",),
        failure=("collision", "reach", "visibility", "timeout"),
        roles=(("target", "operable"),), reach=("target",)),
    "activate": Op(
        pre=("{target}.off",), add=("{target}.on", "{actor}.at_{target}"),
        delete=("{target}.off", "{actor}.at_*"), hands=1,
        contacts=(("{actor}.hand", "{target}"),), observe=("{target}",),
        failure=("collision", "reach", "visibility", "timeout"),
        roles=(("target", "operable"),), reach=("target",)),
}

# invariant -> registry inputs a verifier needs before it can evaluate it
INVARIANTS = {
    "allowed_contacts_only": ("scene",),
    "support_valid": ("scene", "task_tolerances"),
    "no_drops": ("scene", "contact_materials"),
    "within_capacity": ("capabilities",),
    "spill_screen_passed": ("scene", "task_tolerances"),
    "no_interpersonal_contact": ("scene", "task_tolerances"),
}
