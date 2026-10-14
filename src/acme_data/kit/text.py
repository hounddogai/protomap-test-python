"""Small string helpers shared by every area."""

from __future__ import annotations


def normalize(s: str) -> str:
    """Trims a value and lowers its case, so lookups ignore how people typed it."""
    trimmed = s.strip()
    if len(trimmed) == 0:
        return ""
    return trimmed.lower()


def slugify(s: str) -> str:
    """Turns a display name into a lowercase, dash-separated key."""
    parts = s.strip().lower().split(" ")
    kept: list[str] = []
    for part in parts:
        if len(part) > 0:
            kept.append(part)
    return "-".join(kept)


def truncate(s: str, limit: int) -> str:
    """Shortens a value to at most limit characters, marking the cut with an ellipsis."""
    if len(s) <= limit:
        return s
    if limit <= 3:
        return s[:limit]
    return s[:limit - 3] + "..."


def mask_tail(s: str, keep: int) -> str:
    """Masks all but the last keep characters, as receipts and logs show references."""
    if len(s) <= keep:
        return s
    hidden = len(s) - keep
    return "*" * hidden + s[len(s) - keep:]


def word_count(s: str) -> int:
    count = 0
    for word in s.strip().split(" "):
        if len(word) > 0:
            count += 1
    return count


def contains_any(s: str, words: list[str]) -> bool:
    """Reports whether any of the words occurs in s, ignoring case."""
    lowered = s.lower()
    for word in words:
        if word.lower() in lowered:
            return True
    return False


def join_non_empty(parts: list[str], sep: str) -> str:
    kept: list[str] = []
    for part in parts:
        clean = part.strip()
        if clean != "":
            kept.append(clean)
    return sep.join(kept)


def first_non_empty(parts: list[str]) -> str:
    for part in parts:
        if part.strip() != "":
            return part
    return ""


def fit(s: str, width: int) -> str:
    """Pads or cuts a value to exactly width characters, for fixed-width output."""
    if len(s) > width:
        return s[:width]
    return s.ljust(width, " ")
