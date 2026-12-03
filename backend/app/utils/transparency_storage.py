"""Bounded JSON validation for normalized transparency, never raw provider bodies."""

import json
import math
from typing import Any

MAX_TRANSPARENCY_BYTES = 262_144


def bounded_transparency(value: object, *, depth: int = 0) -> Any:
    if depth > 8:
        raise ValueError("Transparency nesting exceeds its storage limit.")
    if value is None or isinstance(value, bool):
        return value
    if type(value) is int and len(str(value)) <= 64:
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, str) and len(value) <= 16_384:
        return value
    if isinstance(value, list) and len(value) <= 500:
        return [bounded_transparency(item, depth=depth + 1) for item in value]
    if isinstance(value, dict) and len(value) <= (150 if depth == 0 else 500):
        if any(not isinstance(key, str) or len(key) > (16384 if key.startswith("https://") else 100) for key in value):
            raise ValueError("Invalid transparency key.")
        result = {key: bounded_transparency(item, depth=depth + 1) for key, item in value.items()}
        if depth == 0 and len(json.dumps(result, allow_nan=False).encode()) > MAX_TRANSPARENCY_BYTES:
            raise ValueError("Transparency exceeds its storage limit.")
        return result
    raise ValueError("Invalid transparency value.")
