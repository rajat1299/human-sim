"""Import one capture export into pseudonymous SI trial records.

Export folder: session.json plus the CSV or raw files it names. See PROTOCOL.md.
Raw files are hashed and never copied. Consent records are read and never copied.

    python -m studies.measurement.ingest import EXPORT --registration R --consents C --out DIR --ledger L
    python -m studies.measurement.ingest delete DIR L p001

Every import and deletion is appended to the ledger, and evaluation refuses data
that does not match it.
"""
import argparse
import csv
import hashlib
import json
import math
import re
import shutil
from itertools import product
from pathlib import Path

from .records import PARTICIPANT, MeasuredTrial, Registration

# dimension -> unit -> factor to SI
UNITS = {"time": {"s": 1.0, "ms": 1e-3, "us": 1e-6},
         "length": {"m": 1.0, "mm": 1e-3, "cm": 1e-2},
         "force": {"n": 1.0},
         "torque": {"nm": 1.0},
         "angle": {"rad": 1.0, "deg": math.pi / 180}}
# column prefix -> dimension. x, y, z of a vector must arrive together.
COLUMNS = {"wrist": "length", "force": "force", "torque": "torque", "angle": "angle"}
FRAME = "x_right_y_up_z_toward_user"


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inside(folder, name):
    path = (folder / name).resolve()
    if not path.is_relative_to(folder.resolve()):
        raise ValueError(f"stream file escapes the export folder: {name}")
    return path


def factor(dimension, unit):
    if unit.lower() not in UNITS[dimension]:
        raise ValueError(f"unit {unit!r} is not a {dimension} unit")
    return UNITS[dimension][unit.lower()]


def target_factor(target, unit):
    prefix, _, axis = target.rpartition("_")
    if prefix not in COLUMNS or axis not in "xyz" or len(axis) != 1:
        raise ValueError(f"unknown column name {target!r}")
    return factor(COLUMNS[prefix], unit)


def check_lock(registration_path, ledger):
    """The registration, only if it is byte for byte the one locked in the ledger."""
    lock = Path(ledger) / "registration.lock"
    if not lock.exists():
        raise ValueError("register before importing or evaluating")
    record = json.loads(lock.read_text())
    if record["sha256"] != digest(registration_path):
        raise ValueError("registration changed after it was locked")
    return Registration.model_validate_json(Path(registration_path).read_text()), record


def check_consent(consents_path, participant):
    consent = json.loads(Path(consents_path).read_text()).get(participant)
    if not consent or consent.get("consented") is not True or consent.get("withdrawn") is not False:
        raise ValueError(f"no current consent for {participant}")


def log_data(ledger, **entry):
    with open(Path(ledger) / "data.jsonl", "a") as f:
        f.write(json.dumps(entry) + "\n")


def read_stream(path, spec):
    """CSV -> (t seconds relative to the shared sync event, SI columns)."""
    time_column, time_unit = spec["time"]
    scale = factor("time", time_unit)
    targets = [target for target, _ in spec["columns"].values()]
    if len(set(targets)) != len(targets):
        raise ValueError("two source columns map to one name")
    for target in targets:
        if {f"{target[:-1]}{axis}" for axis in "xyz"} - set(targets):
            raise ValueError(f"{target}: x, y and z must all be mapped")
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"empty stream: {path.name}")
    wanted = {time_column, *spec["columns"]}
    if not wanted <= rows[0].keys():
        raise ValueError(f"{path.name} lacks columns {sorted(wanted - rows[0].keys())}")

    def number(row, column, to_si):
        value = float(row[column]) * to_si
        if not math.isfinite(value):
            raise ValueError(f"nonfinite value in {path.name}:{column}")
        return value

    t = [number(r, time_column, scale) - spec["sync_event"] * scale for r in rows]
    if any(a >= b for a, b in zip(t, t[1:])):
        raise ValueError(f"timestamps not strictly increasing: {path.name}")
    columns = {target: tuple(number(r, source, target_factor(target, unit)) for r in rows)
               for source, (target, unit) in spec["columns"].items()}
    return tuple(t), columns


def _same_signal(a, b):
    """The same samples to a micrometre (or micro-unit), however units or sync were written."""
    # an idle sensor can repeat itself; a signal that moves does not
    if not any(len(set(c)) > 1 for c in a.get("columns", {}).values()):
        return False
    if a.get("columns", {}).keys() != b.get("columns", {}).keys() or len(a["t"]) != len(b.get("t", ())):
        return False
    pairs = [([x - a["t"][0] for x in a["t"]], [x - b["t"][0] for x in b["t"]]),
             *((a["columns"][k], b["columns"][k]) for k in a["columns"])]
    return all(math.isclose(x, y, rel_tol=0, abs_tol=1e-6) for u, v in pairs for x, y in zip(u, v))


def import_export(export, registration_path, consents_path, out, ledger):
    export, out = Path(export), Path(out)
    resolved = out.resolve()
    if any((parent / ".git").exists() for parent in (resolved, *resolved.parents)):
        raise ValueError("refusing to write participant data inside a git working tree")
    registration, lock = check_lock(registration_path, ledger)
    session = json.loads((export / "session.json").read_text())
    if {"registration_sha256", "evidence_source"} & session.keys():
        raise ValueError("an export cannot set its own registration or evidence source")
    if session.pop("frame", None) != FRAME:
        raise ValueError(f"export must declare frame {FRAME}; transforms are never guessed")

    participant = session["participant_id"]
    if not re.match(PARTICIPANT, participant):
        raise ValueError("participant_id must be a pseudonym such as p001")
    check_consent(consents_path, participant)

    split = registration.participant_splits.get(participant)
    layout_split = registration.layout_splits.get(session["layout_id"])
    if split is None or split != layout_split:
        raise ValueError("participant and layout must be registered to the same split")
    if session["task_id"] not in registration.tasks:
        raise ValueError("unregistered task")
    groups = session["groups"]
    if set(groups) != set(registration.group_levels) or any(
            groups[name] not in levels for name, levels in registration.group_levels.items()):
        raise ValueError("trial groups must use the prespecified group variables and levels")

    instruments = {i.id: i for i in registration.instruments}
    streams = []
    for spec in session.pop("streams", []):
        instrument = instruments.get(spec["instrument"])
        if instrument is None:
            raise ValueError(f"unregistered instrument {spec['instrument']}")
        path = inside(export, spec["file"])
        stream = {"instrument": instrument.id, "sha256": digest(path)}
        if instrument.kind != "camera":  # video stays where it is, only its digest travels
            stream["t"], stream["columns"] = read_stream(path, spec)
        streams.append(stream)
    if session.get("endpoint_m") is not None:
        session["endpoint_m"] = tuple(session["endpoint_m"])

    trial = MeasuredTrial.model_validate({
        **session, "streams": tuple(streams), "registration_sha256": lock["sha256"],
        "evidence_source": registration.evidence_source})
    target = out / "trials" / f"{trial.participant_id}__{trial.trial_id}.json"
    if any(out.glob(f"trials/*__{trial.trial_id}.json")):
        raise ValueError(f"duplicate trial_id {trial.trial_id}")
    # One measurement must not count twice, whether the file was copied or saved again.
    # One video may cover several trials of the same person.
    # ponytail: exact values only; a deliberately altered copy is not detectable here.
    record = json.loads(trial.model_dump_json())
    for other in out.glob("trials/*.json"):
        seen = json.loads(other.read_text())
        same_person = seen["participant_id"] == trial.participant_id
        for new, old in product(record["streams"], seen["streams"]):
            video = instruments[new["instrument"]].kind == "camera"
            if video and same_person:
                continue
            if new["sha256"] == old["sha256"] or _same_signal(new, old):
                raise ValueError(f"a capture in {trial.trial_id} was already imported as {other.stem}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(trial.model_dump_json())
    log_data(ledger, op="import", trial_id=trial.trial_id, sha256=digest(target))
    return target


def delete_participant(out, ledger, participant):
    """Remove a participant's imported trials and every report derived from the dataset.

    Raw captures and consent records are the operator's to delete; see PROTOCOL.md.
    Fails loudly rather than reporting a deletion that did not happen.
    """
    out = Path(out)
    if not re.match(PARTICIPANT, participant):
        raise ValueError("not a participant pseudonym")
    paths = list(out.glob(f"trials/{participant}__*.json"))
    if not paths:
        raise ValueError(f"nothing to delete for {participant} in {out}")
    # Reports first: if this fails, the trials are still there and the command can be rerun.
    if (out / "reports").exists():
        shutil.rmtree(out / "reports")  # raises on a symlink or a permission problem
    for path in paths:
        log_data(ledger, op="delete", trial_id=path.stem.split("__", 1)[1], sha256=digest(path))
        path.unlink()
    return len(paths)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("import")
    add.add_argument("export")
    add.add_argument("--registration", required=True)
    add.add_argument("--consents", required=True)
    add.add_argument("--out", required=True)
    add.add_argument("--ledger", required=True)
    delete = commands.add_parser("delete")
    delete.add_argument("out")
    delete.add_argument("ledger")
    delete.add_argument("participant")
    args = parser.parse_args(argv)
    if args.command == "import":
        print(import_export(args.export, args.registration, args.consents, args.out, args.ledger))
    else:
        print(f"removed {delete_participant(args.out, args.ledger, args.participant)} trials")


if __name__ == "__main__":
    main()
