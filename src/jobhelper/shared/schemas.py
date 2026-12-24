"""Turns Pydantic models into strict JSON Schemas for structured AI output (Section 9)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

# Only keywords that strict structured output accepts. Pydantic still enforces the rest.
_KEPT = {
    "$ref",
    "anyOf",
    "const",
    "description",
    "enum",
    "items",
    "maximum",
    "maxItems",
    "minimum",
    "minItems",
    "type",
}


class SchemaNotStrictError(ValueError):
    """The model uses something that strict structured output cannot express."""


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Close every object, require every property and drop unsupported keywords."""
    raw = model.model_json_schema(mode="validation")
    definitions = raw.pop("$defs", {})
    result = _strict(raw, model.__name__)
    if definitions:
        result["$defs"] = {name: _strict(node, name) for name, node in definitions.items()}
    return result


def _strict(node: dict[str, Any], where: str) -> dict[str, Any]:
    if "oneOf" in node or "allOf" in node:
        raise SchemaNotStrictError(f"{where} uses oneOf or allOf")
    result = {key: value for key, value in node.items() if key in _KEPT}
    if "anyOf" in result:
        result["anyOf"] = [_strict(option, where) for option in result["anyOf"]]
    if isinstance(result.get("items"), dict):
        result["items"] = _strict(result["items"], f"{where}[]")
    if node.get("type") == "object":
        properties: dict[str, Any] | None = node.get("properties")
        if properties is None or node.get("additionalProperties") is not False:
            raise SchemaNotStrictError(f"{where} allows free-form properties")
        result["properties"] = {
            name: _strict(child, f"{where}.{name}") for name, child in properties.items()
        }
        result["required"] = list(properties)
        result["additionalProperties"] = False
    return result
