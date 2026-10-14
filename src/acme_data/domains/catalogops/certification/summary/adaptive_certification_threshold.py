"""Adaptive certification thresholds: the record, its validation rules, stores, calculation, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveCertificationThresholdStatus(StrEnum):
    """Where a adaptive certification threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveCertificationThreshold:
    """A adaptive certification threshold as the certification team keeps it."""

    code: str
    label: str
    summary: str
    region: str
    partition: str
    quantity: int
    status: AdaptiveCertificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCertificationThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCertificationThresholdStatus) -> bool:
        match self.status:
            case AdaptiveCertificationThresholdStatus.NEW:
                match next_:
                    case AdaptiveCertificationThresholdStatus.DONE | AdaptiveCertificationThresholdStatus.FAILED:
                        return True
                return False
            case AdaptiveCertificationThresholdStatus.QUEUED:
                return next_ == AdaptiveCertificationThresholdStatus.RUNNING
            case AdaptiveCertificationThresholdStatus.RUNNING:
                match next_:
                    case AdaptiveCertificationThresholdStatus.DONE | AdaptiveCertificationThresholdStatus.FAILED:
                        return True
                return False
            case AdaptiveCertificationThresholdStatus.DONE:
                return next_ == AdaptiveCertificationThresholdStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveCertificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive certification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> AdaptiveCertificationThreshold:
        return AdaptiveCertificationThreshold(
            code=self.code,
            label=self.label,
            summary=self.summary,
            region=self.region,
            partition=self.partition,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_adaptive_certification_threshold(code: str, label: str) -> AdaptiveCertificationThreshold:
    """Starts a adaptive certification threshold in status new."""
    return AdaptiveCertificationThreshold(
        code=code,
        label=label,
        summary="",
        region="",
        partition="",
        quantity=0,
        status=AdaptiveCertificationThresholdStatus.NEW,
    )


class AdaptiveCertificationThresholdRule(Protocol):
    """A rule a adaptive certification threshold must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCertificationThreshold) -> list[str]: ...


@dataclass
class AdaptiveCertificationThresholdAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: AdaptiveCertificationThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is inconsistent"]
        return []


@dataclass
class AdaptiveCertificationThresholdCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveCertificationThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveCertificationThresholdRequiredSummaryRule:
    message: str

    def check(self, item: AdaptiveCertificationThreshold) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCertificationThresholdRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveCertificationThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCertificationThresholdValidator:
    """Runs every rule of a adaptive certification threshold."""

    rules: list[AdaptiveCertificationThresholdRule]

    def validate(self, item: AdaptiveCertificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveCertificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCertificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_certification_threshold_validator() -> AdaptiveCertificationThresholdValidator:
    return AdaptiveCertificationThresholdValidator(
        rules=[AdaptiveCertificationThresholdAllowedPartitionRule(allowed=["weighted"]), AdaptiveCertificationThresholdCodePrefixRule(prefix="OPS"), AdaptiveCertificationThresholdRequiredSummaryRule(message="adaptive certification threshold needs a value"), AdaptiveCertificationThresholdRequiredCodeRule(message="adaptive certification threshold needs a value")],
    )


class AdaptiveCertificationThresholdStore(Protocol):
    """Keeps adaptive certification thresholds by code."""

    def find(self, code: str) -> AdaptiveCertificationThreshold | None: ...

    def save(self, item: AdaptiveCertificationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveCertificationThreshold]: ...


@dataclass
class MemoryAdaptiveCertificationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveCertificationThreshold]
    order: list[str]

    def find(self, code: str) -> AdaptiveCertificationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveCertificationThreshold) -> None:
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

    def list(self) -> list[AdaptiveCertificationThreshold]:
        out: list[AdaptiveCertificationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_certification_threshold_store() -> AdaptiveCertificationThresholdStore:
    return MemoryAdaptiveCertificationThresholdStore(items={}, order=[])


@dataclass
class CachedAdaptiveCertificationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveCertificationThresholdStore
    entries: dict[str, AdaptiveCertificationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveCertificationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveCertificationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveCertificationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveCertificationThreshold]:
        return self.inner.list()


def new_cached_adaptive_certification_threshold_store(
    inner: MemoryAdaptiveCertificationThresholdStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveCertificationThresholdStore:
    return CachedAdaptiveCertificationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveCertificationThresholdQuery:
    """Selects adaptive certification thresholds. Empty fields match all."""

    region: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveCertificationThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveCertificationThreshold]) -> list[AdaptiveCertificationThreshold]:
        matched: list[AdaptiveCertificationThreshold] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_certification_thresholds(
    store: AdaptiveCertificationThresholdStore,
    query: AdaptiveCertificationThresholdQuery,
) -> list[AdaptiveCertificationThreshold]:
    return query.apply(store.list())


class AdaptiveCertificationThresholdAdjuster(Protocol):
    """One step of the adaptive certification threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCertificationThreshold, value: float) -> float: ...


@dataclass
class RegionAdaptiveCertificationThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: AdaptiveCertificationThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveCertificationThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveCertificationThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveCertificationThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveCertificationThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveCertificationThresholdEngine:
    """Runs the adaptive certification threshold steps in order and keeps a trace of each."""

    steps: list[AdaptiveCertificationThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveCertificationThreshold) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveCertificationThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_certification_threshold_engine(flags: Registry) -> AdaptiveCertificationThresholdEngine:
    return AdaptiveCertificationThresholdEngine(
        steps=[RegionAdaptiveCertificationThresholdAdjuster(factors={"north": 0.74}), CapAdaptiveCertificationThresholdAdjuster(cap=13460.0), FlaggedAdaptiveCertificationThresholdAdjuster(flags=flags, flag="adaptive-certification-threshold-manual", percent=7.1)],
        trace=[],
        floor=2.4,
        ceiling=12550.2,
    )


@dataclass
class AdaptiveCertificationThresholdReport:
    """Totals of adaptive certification thresholds by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_adaptive_certification_threshold_report(
    title: str,
    items: list[AdaptiveCertificationThreshold],
    clock: Clock,
) -> AdaptiveCertificationThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveCertificationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_adaptive_certification_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_certification_threshold_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
