# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The catalog: every component a circuit can hold, its ports and its fields, as plain data.

A client, such as the web app, reads the catalog to learn which components
exist, which fields each has and where it can be connected, and draws its
forms and nodes from it. The catalog is built from the spec classes, so it
cannot drift from the components that run.

Example:
    >>> import json
    >>> from tango_core.config import catalog
    >>> entry = next(c for c in catalog()["components"] if c["type"] == "reservoir")
    >>> entry["fields"][0]["name"], entry["fields"][0]["unit"]
    ('reservoir_depth', 'm')
    >>> _ = json.dumps(catalog())
"""

from __future__ import annotations

import copy
import enum
import types
import typing
from importlib.metadata import version
from typing import Any

from tango_core.config.specs import SPEC_CLASSES, ComponentSpec

BOUNDS = (
    ("minimum", "minimum"),
    ("exclusive_minimum", "exclusiveMinimum"),
    ("maximum", "maximum"),
    ("exclusive_maximum", "exclusiveMaximum"),
)
"""Catalog key and JSON-schema key of each bound."""


def catalog() -> dict[str, Any]:
    """Every component a circuit can hold, as data that ``json.dumps`` accepts.

    Returns:
        ``{"tango_core": <installed version>, "components": [...]}``; each
        component has its ``type``, ``variant``, ``title``, ``ports`` and
        ``fields``, the fields in the order a form shows them.
    """
    return {
        "tango_core": version("tango-core"),
        "components": [component_entry(spec) for spec in SPEC_CLASSES.values()],
    }


def component_entry(spec: type[ComponentSpec]) -> dict[str, Any]:
    """The catalog entry of one spec class."""
    schema = spec.model_json_schema()["properties"]
    return {
        "type": spec.TYPE,
        "variant": spec.VARIANT,
        "title": f"{spec.TYPE.replace('_', ' ').capitalize()} ({spec.VARIANT})",
        "ports": [
            {
                "name": name,
                "direction": "in" if name.startswith("in") else "out",
                "kinds": sorted(str(kind) for kind in kinds),
            }
            for name, kinds in spec.PORTS.items()
        ],
        "fields": [field_entry(spec, name, schema[name]) for name in spec.model_fields],
    }


def field_entry(spec: type[ComponentSpec], name: str, schema: dict[str, Any]) -> dict[str, Any]:
    """The catalog entry of one field, from its type, its metadata and its JSON schema."""
    field = spec.model_fields[name]
    extra = field.json_schema_extra if isinstance(field.json_schema_extra, dict) else {}
    derived = bool(extra.get("derived"))
    value_type = plain_type(field.annotation)
    bounds_schema: dict[str, Any] = next(
        (s for s in schema.get("anyOf", [schema]) if s.get("type") != "null"),
        {},
    )
    choices = None
    if isinstance(value_type, type) and issubclass(value_type, enum.Enum):
        kind = "choice"
        choices = [member.value for member in value_type]
    elif value_type is bool:
        kind = "boolean"
    elif value_type is int:
        kind = "integer"
    elif value_type is float:
        kind = "number"
    else:
        kind = "block"
    default = None if derived else field.get_default(call_default_factory=True)
    return {
        "name": name,
        "kind": kind,
        "unit": extra.get("unit"),
        "default": default.value if isinstance(default, enum.Enum) else copy.deepcopy(default),
        **{key: bounds_schema.get(schema_key) for key, schema_key in BOUNDS},
        "choices": choices,
        "review": bool(extra.get("review")),
        "derived": derived,
        "description": field.description,
    }


def plain_type(annotation: Any) -> Any:
    """``annotation`` without ``| None`` and ``Annotated``: ``PositiveFloat | None`` gives ``float``."""
    if isinstance(annotation, types.UnionType) or typing.get_origin(annotation) is typing.Union:
        annotation = next(arg for arg in typing.get_args(annotation) if arg is not type(None))
    if typing.get_origin(annotation) is typing.Annotated:
        annotation = typing.get_args(annotation)[0]
    return annotation
