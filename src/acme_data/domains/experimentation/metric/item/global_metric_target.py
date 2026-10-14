"""Global metric targets: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.variant_record.default_variant_record import (
    default_variant_record_weight,
)
from acme_data.domains.experimentation.variant.variant_record.variant_bundle import VariantBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class GlobalMetricTargetStatus(StrEnum):
    """Where a global metric target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalMetricTarget:
    """One global metric target, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    ratio: float
    sequence: int
    attempts: int
    status: GlobalMetricTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMetricTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalMetricTargetStatus) -> bool:
        match self.status:
            case GlobalMetricTargetStatus.NEW:
                match next_:
                    case GlobalMetricTargetStatus.DONE:
                        return True
                return False
            case GlobalMetricTargetStatus.QUEUED:
                return next_ == GlobalMetricTargetStatus.DONE
            case GlobalMetricTargetStatus.RUNNING:
                match next_:
                    case GlobalMetricTargetStatus.FAILED:
                        return True
                return False
            case GlobalMetricTargetStatus.DONE:
                return next_ == GlobalMetricTargetStatus.FAILED
        return False

    def move_to(self, next_: GlobalMetricTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global metric target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(self.ratio * float(self.attempts), 2)

    def copy(self) -> GlobalMetricTarget:
        return GlobalMetricTarget(
            code=self.code,
            label=self.label,
            phone=self.phone,
            ratio=self.ratio,
            sequence=self.sequence,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_metric_target(code: str, label: str) -> GlobalMetricTarget:
    """Starts a global metric target in status new."""
    return GlobalMetricTarget(
        code=code,
        label=label,
        phone="",
        ratio=0.0,
        sequence=0,
        attempts=0,
        status=GlobalMetricTargetStatus.NEW,
    )


class GlobalMetricTargetRule(Protocol):
    """A rule a global metric target must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMetricTarget) -> list[str]: ...


@dataclass
class GlobalMetricTargetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: GlobalMetricTarget) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalMetricTargetRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlobalMetricTarget) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class GlobalMetricTargetCodeLengthRule:
    max_length: int

    def check(self, item: GlobalMetricTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMetricTargetValidator:
    """Runs every rule of a global metric target."""

    rules: list[GlobalMetricTargetRule]

    def validate(self, item: GlobalMetricTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalMetricTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMetricTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_metric_target_validator() -> GlobalMetricTargetValidator:
    return GlobalMetricTargetValidator(
        rules=[GlobalMetricTargetAttemptsRangeRule(min=80, max=3600), GlobalMetricTargetRatioRangeRule(min=8.8, max=1634.1), GlobalMetricTargetCodeLengthRule(max_length=120)],
    )


class GlobalMetricTargetStore(Protocol):
    """Keeps global metric targets by code."""

    def find(self, code: str) -> GlobalMetricTarget | None: ...

    def save(self, item: GlobalMetricTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMetricTarget]: ...


@dataclass
class MemoryGlobalMetricTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMetricTarget]
    order: list[str]

    def find(self, code: str) -> GlobalMetricTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMetricTarget) -> None:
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

    def list(self) -> list[GlobalMetricTarget]:
        out: list[GlobalMetricTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_metric_target_store() -> GlobalMetricTargetStore:
    return MemoryGlobalMetricTargetStore(items={}, order=[])


@dataclass
class CachedGlobalMetricTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMetricTargetStore
    entries: dict[str, GlobalMetricTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMetricTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMetricTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMetricTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMetricTarget]:
        return self.inner.list()


def new_cached_global_metric_target_store(
    inner: MemoryGlobalMetricTargetStore,
    ttl: int,
    clock: Clock,
) -> GlobalMetricTargetStore:
    return CachedGlobalMetricTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMetricTargetQuery:
    """Selects global metric targets. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMetricTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMetricTarget]) -> list[GlobalMetricTarget]:
        matched: list[GlobalMetricTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_metric_targets(
    store: GlobalMetricTargetStore,
    query: GlobalMetricTargetQuery,
) -> list[GlobalMetricTarget]:
    return query.apply(store.list())


def global_metric_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_global_metric_target(score: float) -> str:
    """Names the band a global metric target score falls in."""
    if score < 18.0:
        return "watch"
    if score < 61.7:
        return "critical"
    if score < 66.9:
        return "low"
    if score < 89.9:
        return "medium"
    return "high"


def global_metric_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_metric_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4254.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4254.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_variant_bundles_for_target(items: list[VariantBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_global_metric_targets_from_bundle(items: list[VariantBundle]) -> list[GlobalMetricTarget]:
    out: list[GlobalMetricTarget] = []
    for item in items:
        derived = new_global_metric_target(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_global_metric_target(item: GlobalMetricTarget) -> float:
    return default_variant_record_weight(4, True)
