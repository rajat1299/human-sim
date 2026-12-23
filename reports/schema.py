"""JSON Schema for the studio bundle, the source of the generated TypeScript types."""

from .bundle import Bundle


def _draft7_tuples(node):
    # json-schema-to-typescript reads the older `items: [...]` form of fixed tuples.
    if isinstance(node, list):
        return [_draft7_tuples(v) for v in node]
    if not isinstance(node, dict):
        return node
    node = {k: _draft7_tuples(v) for k, v in node.items() if k != "discriminator"}
    if "prefixItems" in node:
        node["items"] = node.pop("prefixItems")
        node["additionalItems"] = False
    # Drop field annotations (they become needless aliases), not a property named "title".
    if node.get("type") != "object" and isinstance(node.get("title"), str):
        node.pop("title")
    return node


def studio_schema() -> dict:
    return _draft7_tuples(Bundle.model_json_schema(by_alias=True, mode="serialization"))
