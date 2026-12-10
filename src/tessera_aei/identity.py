"""Content identity of framework records.

A record's identity is the SHA-256 of its canonical JSON form: keys sorted, no insignificant
whitespace, UTF-8, no NaN or infinity. Equal content therefore gives an equal digest regardless
of key order or formatting. The idea follows RFC 8785 (JSON Canonicalization Scheme,
doi:10.17487/RFC8785) but numbers are written with Python's shortest round-trip formatting,
so this is not a complete RFC 8785 implementation.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel

DIGEST_PREFIX = "sha256:"


def _plain(obj: Any) -> Any:
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    return obj


def canonical_json(obj: Any) -> str:
    """Canonical JSON text of a JSON-compatible value or a pydantic model."""
    return json.dumps(_plain(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(obj: Any) -> str:
    """``sha256:<hex>`` digest of the canonical JSON form."""
    return DIGEST_PREFIX + hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()
