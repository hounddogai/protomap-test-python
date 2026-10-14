"""Manual dead letter baselines: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.ledger.dead_letter_policy import DeadLetterPolicy
from acme_data.domains.streaming.dead_letter.ledger.pending_dead_letter_group import (
    normalize_pending_dead_letter_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualDeadLetterBaselineStatus(StrEnum):
    """Where a manual dead letter baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualDeadLetterBaseline:
    """A manual dead letter baseline as the dead letter team keeps it."""

    code: str
    title: str
    active: bool
    owner_id: str
    weight: float
    unit: str
    status: ManualDeadLetterBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeadLetterBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualDeadLetterBaselineStatus) -> bool:
        match self.status:
            case ManualDeadLetterBaselineStatus.IDLE:
                return next_ == ManualDeadLetterBaselineStatus.DRAINING or next_ == ManualDeadLetterBaselineStatus.STOPPED
            case ManualDeadLetterBaselineStatus.WARMING:
                match next_:
                    case ManualDeadLetterBaselineStatus.DRAINING:
                        return True
                return False
            case ManualDeadLetterBaselineStatus.READY:
                match next_:
                    case ManualDeadLetterBaselineStatus.DRAINING | ManualDeadLetterBaselineStatus.STOPPED:
                        return True
                return False
            case ManualDeadLetterBaselineStatus.DRAINING:
                return next_ == ManualDeadLetterBaselineStatus.STOPPED
        return False

    def move_to(self, next_: ManualDeadLetterBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual dead letter baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> ManualDeadLetterBaseline:
        return ManualDeadLetterBaseline(
            code=self.code,
            title=self.title,
            active=self.active,
            owner_id=self.owner_id,
            weight=self.weight,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_dead_letter_baseline(code: str, title: str) -> ManualDeadLetterBaseline:
    """Starts a manual dead letter baseline in status idle."""
    return ManualDeadLetterBaseline(
        code=code,
        title=title,
        active=False,
        owner_id="",
        weight=0.0,
        unit="",
        status=ManualDeadLetterBaselineStatus.IDLE,
    )


class ManualDeadLetterBaselineRule(Protocol):
    """A rule a manual dead letter baseline must pass. Check returns its problems, or none."""

    def check(self, item: ManualDeadLetterBaseline) -> list[str]: ...


@dataclass
class ManualDeadLetterBaselineWeightRangeRule:
    min: float
    max: float

    def check(self, item: ManualDeadLetterBaseline) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualDeadLetterBaselineTitleLengthRule:
    max_length: int

    def check(self, item: ManualDeadLetterBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeadLetterBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ManualDeadLetterBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualDeadLetterBaselineValidator:
    """Runs every rule of a manual dead letter baseline."""

    rules: list[ManualDeadLetterBaselineRule]

    def validate(self, item: ManualDeadLetterBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualDeadLetterBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDeadLetterBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_dead_letter_baseline_validator() -> ManualDeadLetterBaselineValidator:
    return ManualDeadLetterBaselineValidator(
        rules=[ManualDeadLetterBaselineWeightRangeRule(min=9.6, max=3395.9), ManualDeadLetterBaselineTitleLengthRule(max_length=80), ManualDeadLetterBaselineCodePrefixRule(prefix="REF")],
    )


class ManualDeadLetterBaselineStore(Protocol):
    """Keeps manual dead letter baselines by code."""

    def find(self, code: str) -> ManualDeadLetterBaseline | None: ...

    def save(self, item: ManualDeadLetterBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDeadLetterBaseline]: ...


@dataclass
class MemoryManualDeadLetterBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDeadLetterBaseline]
    order: list[str]

    def find(self, code: str) -> ManualDeadLetterBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDeadLetterBaseline) -> None:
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

    def list(self) -> list[ManualDeadLetterBaseline]:
        out: list[ManualDeadLetterBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_dead_letter_baseline_store() -> ManualDeadLetterBaselineStore:
    return MemoryManualDeadLetterBaselineStore(items={}, order=[])


@dataclass
class CachedManualDeadLetterBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDeadLetterBaselineStore
    entries: dict[str, ManualDeadLetterBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDeadLetterBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDeadLetterBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDeadLetterBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDeadLetterBaseline]:
        return self.inner.list()


def new_cached_manual_dead_letter_baseline_store(
    inner: MemoryManualDeadLetterBaselineStore,
    ttl: int,
    clock: Clock,
) -> ManualDeadLetterBaselineStore:
    return CachedManualDeadLetterBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDeadLetterBaselineQuery:
    """Selects manual dead letter baselines. Empty fields match all."""

    unit: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDeadLetterBaseline) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDeadLetterBaseline]) -> list[ManualDeadLetterBaseline]:
        matched: list[ManualDeadLetterBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_dead_letter_baselines(
    store: ManualDeadLetterBaselineStore,
    query: ManualDeadLetterBaselineQuery,
) -> list[ManualDeadLetterBaseline]:
    return query.apply(store.list())


@dataclass
class ManualDeadLetterBaselineReport:
    """Totals of manual dead letter baselines by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_manual_dead_letter_baseline_report(
    title: str,
    items: list[ManualDeadLetterBaseline],
    clock: Clock,
) -> ManualDeadLetterBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualDeadLetterBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_dead_letter_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_dead_letter_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_dead_letter_baseline(score: float) -> str:
    """Names the band a manual dead letter baseline score falls in."""
    if score < 2.4:
        return "elevated"
    if score < 73.6:
        return "ok"
    return "minimal"


def summarize_dead_letter_policies_for_baseline(items: list[DeadLetterPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_dead_letter_baselines_from_policy(
    items: list[DeadLetterPolicy],
) -> list[ManualDeadLetterBaseline]:
    out: list[ManualDeadLetterBaseline] = []
    for item in items:
        derived = new_manual_dead_letter_baseline(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_manual_dead_letter_baseline(item: ManualDeadLetterBaseline) -> str:
    return normalize_pending_dead_letter_group_code(item.code)
