"""Strict tag policy overrides: the record, its stores, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_score.capped_glossary_term_score import (
    capped_glossary_term_score_bucket,
)
from acme_data.domains.catalogops.glossary_term.term_score.manual_glossary_term_snapshot import (
    ManualGlossaryTermSnapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictTagPolicyOverrideStatus(StrEnum):
    """Where a strict tag policy override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictTagPolicyOverride:
    """One strict tag policy override, with what the planners need to act on it."""

    code: str
    title: str
    drift: float
    grace_days: int
    name: str
    quantity: int
    currency: str
    summary: str
    accuracy: float
    country: str
    ratio: float
    status: StrictTagPolicyOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictTagPolicyOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictTagPolicyOverrideStatus) -> bool:
        match self.status:
            case StrictTagPolicyOverrideStatus.NEW:
                return next_ == StrictTagPolicyOverrideStatus.QUEUED
            case StrictTagPolicyOverrideStatus.QUEUED:
                match next_:
                    case StrictTagPolicyOverrideStatus.DONE | StrictTagPolicyOverrideStatus.FAILED:
                        return True
                return False
            case StrictTagPolicyOverrideStatus.RUNNING:
                match next_:
                    case StrictTagPolicyOverrideStatus.FAILED:
                        return True
                return False
            case StrictTagPolicyOverrideStatus.DONE:
                match next_:
                    case StrictTagPolicyOverrideStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictTagPolicyOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict tag policy override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(self.accuracy * self.ratio, 2)

    def copy(self) -> StrictTagPolicyOverride:
        return StrictTagPolicyOverride(
            code=self.code,
            title=self.title,
            drift=self.drift,
            grace_days=self.grace_days,
            name=self.name,
            quantity=self.quantity,
            currency=self.currency,
            summary=self.summary,
            accuracy=self.accuracy,
            country=self.country,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_tag_policy_override(code: str, title: str) -> StrictTagPolicyOverride:
    """Starts a strict tag policy override in status new."""
    return StrictTagPolicyOverride(
        code=code,
        title=title,
        drift=0.0,
        grace_days=0,
        name="",
        quantity=0,
        currency="",
        summary="",
        accuracy=0.0,
        country="",
        ratio=0.0,
        status=StrictTagPolicyOverrideStatus.NEW,
    )


class StrictTagPolicyOverrideStore(Protocol):
    """Keeps strict tag policy overrides by code."""

    def find(self, code: str) -> StrictTagPolicyOverride | None: ...

    def save(self, item: StrictTagPolicyOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictTagPolicyOverride]: ...


@dataclass
class MemoryStrictTagPolicyOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictTagPolicyOverride]
    order: list[str]

    def find(self, code: str) -> StrictTagPolicyOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictTagPolicyOverride) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[StrictTagPolicyOverride]:
        out: list[StrictTagPolicyOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_tag_policy_override_store() -> StrictTagPolicyOverrideStore:
    return MemoryStrictTagPolicyOverrideStore(items={}, order=[])


@dataclass
class CachedStrictTagPolicyOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictTagPolicyOverrideStore
    entries: dict[str, StrictTagPolicyOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictTagPolicyOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictTagPolicyOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictTagPolicyOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictTagPolicyOverride]:
        return self.inner.list()


def new_cached_strict_tag_policy_override_store(
    inner: MemoryStrictTagPolicyOverrideStore,
    ttl: int,
    clock: Clock,
) -> StrictTagPolicyOverrideStore:
    return CachedStrictTagPolicyOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictTagPolicyOverrideQuery:
    """Selects strict tag policy overrides. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictTagPolicyOverride) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictTagPolicyOverride]) -> list[StrictTagPolicyOverride]:
        matched: list[StrictTagPolicyOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_tag_policy_overrides(
    store: StrictTagPolicyOverrideStore,
    query: StrictTagPolicyOverrideQuery,
) -> list[StrictTagPolicyOverride]:
    return query.apply(store.list())


@dataclass
class StrictTagPolicyOverrideReport:
    """Totals of strict tag policy overrides by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_strict_tag_policy_override_report(
    title: str,
    items: list[StrictTagPolicyOverride],
    clock: Clock,
) -> StrictTagPolicyOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictTagPolicyOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_strict_tag_policy_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_strict_tag_policy_override_code(code: str) -> str:
    """Puts a strict tag policy override code in its canonical STPO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STPO-"):
        return clean
    return f"STPO-{clean.replace(' ', '-')}"


def summarize_manual_glossary_term_snapshots_for_override(
    items: list[ManualGlossaryTermSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_strict_tag_policy_overrides_from_snapshot(
    items: list[ManualGlossaryTermSnapshot],
) -> list[StrictTagPolicyOverride]:
    out: list[StrictTagPolicyOverride] = []
    for item in items:
        derived = new_strict_tag_policy_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_strict_tag_policy_override(item: StrictTagPolicyOverride) -> str:
    return capped_glossary_term_score_bucket(item.weighted_value())
