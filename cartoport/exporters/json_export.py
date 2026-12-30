"""Deterministic UTF-8-compatible serialization of the shared model."""

import json
from dataclasses import fields, is_dataclass

from ..models import Color, LayerDocument


def _value(value):
    if isinstance(value, (list, tuple)):
        return [_value(member) for member in value]
    if is_dataclass(value):
        result = {
            member.name: _value(getattr(value, member.name)) for member in fields(value)
        }
        if hasattr(value, "kind"):
            result["kind"] = value.kind
        if isinstance(value, Color):
            result["rgba"] = list(value.rgba)
        return result
    return value


def to_json(document: LayerDocument) -> str:
    """Return canonical JSON with stable key ordering and no non-finite numbers."""
    return (
        json.dumps(
            _value(document),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
        + "\n"
    )
