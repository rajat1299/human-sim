"""Run python -m contracts.generate to regenerate the v1 wire types."""
import json
from pathlib import Path

from pydantic.json_schema import models_json_schema

from . import MODELS


def ts(spec):
    if "$ref" in spec:
        return spec["$ref"].split("/")[-1]
    if "const" in spec:
        return json.dumps(spec["const"])
    if "enum" in spec:
        return " | ".join(map(json.dumps, spec["enum"]))
    if "anyOf" in spec:
        return " | ".join(map(ts, spec["anyOf"]))
    if "prefixItems" in spec:
        return "readonly [" + ", ".join(map(ts, spec["prefixItems"])) + "]"
    if spec["type"] == "array":
        return f"ReadonlyArray<{ts(spec['items'])}>"
    if spec["type"] == "object":
        if "properties" in spec:
            fields = []
            for key, value in spec["properties"].items():
                mark = "" if key in spec.get("required", []) else "?"
                fields.append(f"  readonly {key}{mark}: {ts(value)};")
            return "{\n" + "\n".join(fields) + "\n}"
        values, = spec["patternProperties"].values()
        return f"Readonly<Record<string, {ts(values)}>>"
    return {"integer": "number", "number": "number", "boolean": "boolean",
            "string": "string", "null": "null"}[spec["type"]]


def generate():
    refs, schema = models_json_schema([(m, "validation") for m in MODELS])
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["oneOf"] = list(refs.values())
    types = [f"export type {key} = {ts(value)};"
             for key, value in sorted(schema["$defs"].items())]
    types.append("export type WireRecord = " + " | ".join(map(ts, refs.values())) + ";")
    return {"v1.schema.json": json.dumps(schema, sort_keys=True, indent=2) + "\n",
            "v1.ts": "\n\n".join(types) + "\n"}


if __name__ == "__main__":
    for filename, content in generate().items():
        Path(__file__).with_name(filename).write_text(content)
