"""Identifiers and references."""

from __future__ import annotations

import zlib


def new_id(prefix: str, seq: int) -> str:
    return f"{prefix.upper()}-{str(seq).rjust(6, '0')}"


def short_hash(s: str) -> str:
    return str(zlib.crc32(s.encode()) % 100000).rjust(5, "0")


def is_reference(s: str, prefix: str) -> bool:
    """Reports whether s looks like an identifier NewID made with prefix."""
    if not s.startswith(prefix.upper() + "-"):
        return False
    return len(s) == len(prefix) + 7


def with_check_digit(s: str) -> str:
    return f"{s}{zlib.crc32(s.encode()) % 10}"
