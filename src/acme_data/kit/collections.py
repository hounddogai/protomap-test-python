"""Generic helpers over lists and maps."""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


def filter_items(items: list[T], keep: Callable[[T], bool]) -> list[T]:
    """Returns the items keep accepts, in order."""
    out: list[T] = []
    for item in items:
        if keep(item):
            out.append(item)
    return out


def count_by(items: list[T], key: Callable[[T], str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        counts[key(item)] = counts.get(key(item), 0) + 1
    return counts


def group_by(items: list[T], key: Callable[[T], str]) -> dict[str, list[T]]:
    """Groups items by key, keeping each group in input order."""
    groups: dict[str, list[T]] = {}
    for item in items:
        groups.setdefault(key(item), []).append(item)
    return groups


def first_items(items: list[T], pred: Callable[[T], bool]) -> T | None:
    for item in items:
        if pred(item):
            return item
    return None


def any_match(items: list[T], pred: Callable[[T], bool]) -> bool:
    for item in items:
        if pred(item):
            return True
    return False


def all_match(items: list[T], pred: Callable[[T], bool]) -> bool:
    for item in items:
        if not pred(item):
            return False
    return True


def sum_by(items: list[T], measure: Callable[[T], float]) -> float:
    total = 0.0
    for item in items:
        total += measure(item)
    return total


def chunk(items: list[T], size: int) -> list[list[T]]:
    """Splits items into batches of at most size, the last one shorter."""
    chunks: list[list[T]] = []
    if size <= 0:
        return chunks
    current: list[T] = []
    for item in items:
        current.append(item)
        if len(current) == size:
            chunks.append(current)
            current = []
    if len(current) > 0:
        chunks.append(current)
    return chunks


def sorted_by(items: list[T], score: Callable[[T], float]) -> list[T]:
    """Returns a copy of items ordered by score, highest first. The sort is stable."""
    sorted_ = list(items)
    for i in range(len(sorted_)):
        j = i
        while j > 0 and score(sorted_[j - 1]) < score(sorted_[j]):
            swap = sorted_[j]
            sorted_[j] = sorted_[j - 1]
            sorted_[j - 1] = swap
            j = j - 1
    return sorted_


def unique_strings(values: list[str]) -> list[str]:
    """Drops repeated values, keeping the first of each."""
    seen: dict[str, bool] = {}
    out: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen[value] = True
        out.append(value)
    return out


def take(items: list[T], count: int) -> list[T]:
    out: list[T] = []
    for item in items:
        if len(out) >= count:
            break
        out.append(item)
    return out
