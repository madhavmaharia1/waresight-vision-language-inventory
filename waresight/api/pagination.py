"""Opaque cursor helpers.

The cursor is a base64url encoding of ``"<kind>:<value>"`` (no padding), so clients must treat it
as opaque.  ``value`` is an offset for in-memory lists or the last id for keyset pagination.
"""
from __future__ import annotations

import base64
import binascii


def encode_cursor(kind: str, value: str | int) -> str:
    raw = f"{kind}:{value}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str | None, kind: str) -> str | None:
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
    except (ValueError, binascii.Error, UnicodeDecodeError):
        return None
    prefix = f"{kind}:"
    if not raw.startswith(prefix):
        return None
    return raw[len(prefix):]


def decode_int(cursor: str | None, kind: str) -> int | None:
    value = decode_cursor(cursor, kind)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None
