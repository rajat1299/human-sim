"""Action and invariant catalogue. A new task is data that uses these; a new verb is a
new row. Templates: {actor} {target} {via} {to} {handle} (via, else target) {station}."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Op:
    pre: tuple = ()
    absent: tuple = ()
    add: tuple = ()
    delete: tuple = ()
    needs: tuple = ()  # step fields that must be set
    hands: int = 0  # free hands the actor needs
    contacts: tuple = ()
    observe: tuple = ()
    controls: tuple = ("root", "joints")
    verified: tuple = ()  # termination conditions beyond the added facts
    failure: tuple = ("collision", "reach", "timeout")
    roles: tuple = ()  # (step field, role the object must have)
    gated: bool = False  # inherits the target's scene `requires`


_WALK = Op(add=("{actor}.at_{target}",), delete=("{actor}.at_*",), controls=("root",),
           failure=("collision", "unreachable", "timeout"))

OPS = {
    "approach": _WALK,
    "navigate": _WALK,
    "open": Op(
        pre=("{target}.closed", "{actor}.at_{handle}"), add=("{target}.open",),
        delete=("{target}.closed",), hands=1, contacts=(("hand", "{handle}"),),
        roles=(("target", "openable"),), gated=True),
    "close": Op(
        pre=("{target}.open",), add=("{target}.closed",), delete=("{target}.open",), hands=1,
        contacts=(("hand", "{handle}"),), roles=(("target", "openable"),)),
    "grasp_and_remove": Op(
        absent=("*.holding_{target}",), add=("{actor}.holding_{target}",),
        delete=("{target}.on_*", "{target}.stable_on_*", "{target}.at_*"), hands=1,
        contacts=(("hand", "{target}"),), observe=("{target}",),
        controls=("root", "joints", "grasp_transform"), verified=("grasp_contact_verified",),
        failure=("collision", "reach", "visibility", "grasp", "timeout"),
        roles=(("target", "graspable"),), gated=True),
    "transport": Op(
        pre=("{actor}.holding_{target}",), add=("{actor}.at_{to}", "{target}.at_{to}"),
        delete=("{actor}.at_*", "{target}.at_*"), needs=("to",),
        contacts=(("hand", "{target}"),), controls=("root", "joints", "object_pose"),
        failure=("collision", "drop", "timeout")),
    "fill_and_stop": Op(
        pre=("{actor}.holding_{target}", "{target}.empty", "{via}.off", "{target}.at_{station}"),
        add=("{target}.contains_requested_volume", "{via}.off"), delete=("{target}.empty",),
        needs=("via", "volume_m3"), hands=1, contacts=(("hand", "{target}"), ("hand", "{via}")),
        observe=("{target}",), controls=("joints", "object_pose", "faucet_state"),
        verified=("flow_stopped",), failure=("collision", "reach", "spill", "timeout"),
        roles=(("target", "container"), ("via", "water_source")), gated=True),
    "place": Op(
        pre=("{actor}.holding_{target}",), add=("{target}.stable_on_{to}", "{actor}.at_{to}"),
        delete=("{actor}.holding_{target}", "{actor}.at_*", "{target}.at_*"), needs=("to",),
        contacts=(("hand", "{target}"), ("{target}", "{to}")), observe=("{to}",),
        controls=("root", "joints", "object_pose"), verified=("stable_support_verified",),
        failure=("collision", "reach", "unstable_support", "timeout"),
        roles=(("to", "support"),)),
    "handoff": Op(
        pre=("{actor}.holding_{target}", "{actor}.at_{via}", "{to}.at_{via}"),
        add=("{to}.holding_{target}",), delete=("{actor}.holding_{target}",),
        needs=("via", "to"), contacts=(("hand", "{target}"), ("receiver_hand", "{target}")),
        observe=("{target}",), controls=("joints", "object_pose"),
        verified=("receiver_grasp_verified",), failure=("collision", "reach", "drop", "timeout")),
    "activate": Op(
        pre=("{target}.off",), add=("{target}.on",), delete=("{target}.off",), hands=1,
        contacts=(("hand", "{target}"),), observe=("{target}",),
        failure=("collision", "reach", "visibility", "timeout"),
        roles=(("target", "operable"),), gated=True),
}

# invariant -> registry inputs a verifier needs before it can evaluate it
INVARIANTS = {
    "allowed_contacts_only": ("scene",),
    "support_valid": ("scene", "task_tolerances"),
    "no_drops": ("scene", "contact_materials"),
    "within_capacity": ("capabilities",),
    "spill_screen_passed": ("task_tolerances",),
    "no_interpersonal_contact": ("task_tolerances",),
}
