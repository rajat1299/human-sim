"""Import one capture export into pseudonymous SI trial records.

Export folder: session.json plus the CSV or raw files it names. See PROTOCOL.md.
Raw files are hashed and never copied. Consent records are read and never copied.

    python -m studies.measurement.ingest import EXPORT --registration R --consents C --out DIR
    python -m studies.measurement.ingest delete DIR p001
"""
import argparse
import csv
import hashlib
import json
import math
import re
import shutil
from pathlib import Path

from .records import PARTICIPANT, MeasuredTrial, Registration

# unit -> factor to SI
UNITS = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "m": 1.0, "mm": 1e-3, "cm": 1e-2,
         "rad": 1.0, "deg": math.pi / 180, "n": 1.0, "nm": 1.0}
FRAME = "x_right_y_up_z_toward_user"


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inside(folder, name):
    path = (folder / name).resolve()
    if not path.is_relative_to(folder.resolve()):
        raise ValueError(f"stream file escapes the export folder: {name}")
    return path


def read_stream(path, spec):
    """CSV -> (t seconds relative to the shared sync event, SI columns)."""
    time_column, time_unit = spec["time"]
    scale = UNITS[time_unit.lower()]
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"empty stream: {path.name}")
    wanted = {time_column, *spec["columns"]}
    if not wanted <= rows[0].keys():
        raise ValueError(f"{path.name} lacks columns {sorted(wanted - rows[0].keys())}")

    def number(row, column, factor):
        value = float(row[column]) * factor
        if not math.isfinite(value):
            raise ValueError(f"nonfinite value in {path.name}:{column}")
        return value

    t = [number(r, time_column, scale) - spec["sync_event"] * scale for r in rows]
    if any(a >= b for a, b in zip(t, t[1:])):
        raise ValueError(f"timestamps not strictly increasing: {path.name}")
    columns = {target: tuple(number(r, source, UNITS[unit.lower()]) for r in rows)
               for source, (target, unit) in spec["columns"].items()}
    return tuple(t), columns


def import_export(export, registration_path, consents_path, out):
    export, out = Path(export), Path(out)
    resolved = out.resolve()
    if any((parent / ".git").exists() for parent in (resolved, *resolved.parents)):
        raise ValueError("refusing to write participant data inside a git working tree")
    registration = Registration.model_validate_json(Path(registration_path).read_text())
    session = json.loads((export / "session.json").read_text())
    if session.pop("frame", None) != FRAME:
        raise ValueError(f"export must declare frame {FRAME}; transforms are never guessed")

    participant = session["participant_id"]
    if not re.match(PARTICIPANT, participant):
        raise ValueError("participant_id must be a pseudonym such as p001")
    consent = json.loads(Path(consents_path).read_text()).get(participant)
    if not consent or consent.get("consented") is not True or consent.get("withdrawn") is not False:
        raise ValueError(f"no current consent for {participant}")

    split = registration.participant_splits.get(participant)
    layout_split = registration.layout_splits.get(session["layout_id"])
    if split is None or split != layout_split:
        raise ValueError("participant and layout must be registered to the same split")
    if session["task_id"] not in registration.tasks:
        raise ValueError("unregistered task")
    if set(session["groups"]) != set(registration.group_variables):
        raise ValueError("trial groups must match the prespecified group variables")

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

    trial = MeasuredTrial.model_validate({**session, "streams": tuple(streams)})
    target = out / "trials" / f"{trial.participant_id}__{trial.trial_id}.json"
    if any(out.glob(f"trials/*__{trial.trial_id}.json")):
        raise ValueError(f"duplicate trial_id {trial.trial_id}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(trial.model_dump_json())
    return target


def delete_participant(out, participant):
    """Remove a participant's imported trials and every report derived from the dataset.

    Raw captures and consent records are the operator's to delete; see PROTOCOL.md.
    """
    if not re.match(PARTICIPANT, participant):
        raise ValueError("not a participant pseudonym")
    removed = list(Path(out).glob(f"trials/{participant}__*.json"))
    for path in removed:
        path.unlink()
    shutil.rmtree(Path(out) / "reports", ignore_errors=True)
    return len(removed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("import")
    add.add_argument("export")
    add.add_argument("--registration", required=True)
    add.add_argument("--consents", required=True)
    add.add_argument("--out", required=True)
    delete = commands.add_parser("delete")
    delete.add_argument("out")
    delete.add_argument("participant")
    args = parser.parse_args(argv)
    if args.command == "import":
        print(import_export(args.export, args.registration, args.consents, args.out))
    else:
        print(f"removed {delete_participant(args.out, args.participant)} trials")


if __name__ == "__main__":
    main()
