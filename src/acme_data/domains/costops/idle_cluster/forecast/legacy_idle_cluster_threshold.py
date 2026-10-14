"""Legacy idle cluster thresholds: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyIdleClusterThresholdStatus(StrEnum):
    """Where a legacy idle cluster threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyIdleClusterThreshold:
    """A legacy idle cluster threshold. Its code is unique within a tenant."""

    code: str
    name: str
    category: str
    unit: str
    reviewer: str
    notes: str
    external_ref: str
    amount: float
    updated_at: int
    status: LegacyIdleClusterThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyIdleClusterThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyIdleClusterThresholdStatus) -> bool:
        match self.status:
            case LegacyIdleClusterThresholdStatus.DRAFT:
                return next_ == LegacyIdleClusterThresholdStatus.ACTIVE or next_ == LegacyIdleClusterThresholdStatus.SUSPENDED
            case LegacyIdleClusterThresholdStatus.PENDING:
                return next_ == LegacyIdleClusterThresholdStatus.ACTIVE
            case LegacyIdleClusterThresholdStatus.ACTIVE:
                match next_:
                    case LegacyIdleClusterThresholdStatus.SUSPENDED:
                        return True
                return False
            case LegacyIdleClusterThresholdStatus.SUSPENDED:
                return next_ == LegacyIdleClusterThresholdStatus.CLOSED
        return False

    def move_to(self, next_: LegacyIdleClusterThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy idle cluster threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_exposure(self) -> float:
        return round(float(self.updated_at) + self.amount, 2)

    def copy(self) -> LegacyIdleClusterThreshold:
        return LegacyIdleClusterThreshold(
            code=self.code,
            name=self.name,
            category=self.category,
            unit=self.unit,
            reviewer=self.reviewer,
            notes=self.notes,
            external_ref=self.external_ref,
            amount=self.amount,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_idle_cluster_threshold(code: str, name: str) -> LegacyIdleClusterThreshold:
    """Starts a legacy idle cluster threshold in status draft."""
    return LegacyIdleClusterThreshold(
        code=code,
        name=name,
        category="",
        unit="",
        reviewer="",
        notes="",
        external_ref="",
        amount=0.0,
        updated_at=0,
        status=LegacyIdleClusterThresholdStatus.DRAFT,
    )


class LegacyIdleClusterThresholdRule(Protocol):
    """A rule a legacy idle cluster threshold must pass. Check returns its problems, or none."""

    def check(self, item: LegacyIdleClusterThreshold) -> list[str]: ...


@dataclass
class LegacyIdleClusterThresholdCategoryLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterThreshold) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterThresholdCodeLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterThresholdRequiredCodeRule:
    message: str

    def check(self, item: LegacyIdleClusterThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyIdleClusterThresholdCodePrefixRule:
    prefix: str

    def check(self, item: LegacyIdleClusterThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyIdleClusterThresholdUnitLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterThreshold) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterThresholdUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyIdleClusterThreshold) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyIdleClusterThresholdValidator:
    """Runs every rule of a legacy idle cluster threshold."""

    rules: list[LegacyIdleClusterThresholdRule]

    def validate(self, item: LegacyIdleClusterThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyIdleClusterThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyIdleClusterThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_idle_cluster_threshold_validator() -> LegacyIdleClusterThresholdValidator:
    return LegacyIdleClusterThresholdValidator(
        rules=[LegacyIdleClusterThresholdCategoryLengthRule(max_length=32), LegacyIdleClusterThresholdCodeLengthRule(max_length=3600), LegacyIdleClusterThresholdRequiredCodeRule(message="legacy idle cluster threshold needs an entry"), LegacyIdleClusterThresholdCodePrefixRule(prefix="OPS"), LegacyIdleClusterThresholdUnitLengthRule(max_length=16), LegacyIdleClusterThresholdUpdatedAtRangeRule(min=80, max=120)],
    )


class LegacyIdleClusterThresholdStore(Protocol):
    """Keeps legacy idle cluster thresholds by code."""

    def find(self, code: str) -> LegacyIdleClusterThreshold | None: ...

    def save(self, item: LegacyIdleClusterThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyIdleClusterThreshold]: ...


@dataclass
class MemoryLegacyIdleClusterThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyIdleClusterThreshold]
    order: list[str]

    def find(self, code: str) -> LegacyIdleClusterThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyIdleClusterThreshold) -> None:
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

    def list(self) -> list[LegacyIdleClusterThreshold]:
        out: list[LegacyIdleClusterThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_idle_cluster_threshold_store() -> LegacyIdleClusterThresholdStore:
    return MemoryLegacyIdleClusterThresholdStore(items={}, order=[])


@dataclass
class CachedLegacyIdleClusterThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyIdleClusterThresholdStore
    entries: dict[str, LegacyIdleClusterThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyIdleClusterThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyIdleClusterThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyIdleClusterThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyIdleClusterThreshold]:
        return self.inner.list()


def new_cached_legacy_idle_cluster_threshold_store(
    inner: MemoryLegacyIdleClusterThresholdStore,
    ttl: int,
    clock: Clock,
) -> LegacyIdleClusterThresholdStore:
    return CachedLegacyIdleClusterThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyIdleClusterThresholdQuery:
    """Selects legacy idle cluster thresholds. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyIdleClusterThreshold) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyIdleClusterThreshold]) -> list[LegacyIdleClusterThreshold]:
        matched: list[LegacyIdleClusterThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_idle_cluster_thresholds(
    store: LegacyIdleClusterThresholdStore,
    query: LegacyIdleClusterThresholdQuery,
) -> list[LegacyIdleClusterThreshold]:
    return query.apply(store.list())


class LegacyIdleClusterThresholdStep(Protocol):
    """One step of the legacy idle cluster threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyIdleClusterThreshold, value: float) -> float: ...


@dataclass
class TieredLegacyIdleClusterThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyIdleClusterThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyIdleClusterThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyIdleClusterThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLegacyIdleClusterThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyIdleClusterThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyIdleClusterThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyIdleClusterThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLegacyIdleClusterThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyIdleClusterThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryLegacyIdleClusterThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LegacyIdleClusterThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyIdleClusterThresholdEngine:
    """Runs the legacy idle cluster threshold steps in order and keeps a trace of each."""

    steps: list[LegacyIdleClusterThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyIdleClusterThreshold) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyIdleClusterThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_idle_cluster_threshold_engine(flags: Registry) -> LegacyIdleClusterThresholdEngine:
    return LegacyIdleClusterThresholdEngine(
        steps=[TieredLegacyIdleClusterThresholdAdjuster(bounds=[569.0, 7395.0], rates=[1.1, 0.93]), FlaggedLegacyIdleClusterThresholdAdjuster(flags=flags, flag="legacy-idle-cluster-threshold-weighted", percent=9.1), PercentLegacyIdleClusterThresholdAdjuster(percent=-17.3), RoundingLegacyIdleClusterThresholdAdjuster(step=0.05), MinimumLegacyIdleClusterThresholdAdjuster(minimum=6.1), CategoryLegacyIdleClusterThresholdAdjuster(factors={"south": 1.08})],
        trace=[],
        floor=2.0,
        ceiling=47098.0,
    )


@dataclass
class LegacyIdleClusterThresholdReport:
    """Totals of legacy idle cluster thresholds by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_legacy_idle_cluster_threshold_report(
    title: str,
    items: list[LegacyIdleClusterThreshold],
    clock: Clock,
) -> LegacyIdleClusterThresholdReport:
    groups: dict[str, list[LegacyIdleClusterThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyIdleClusterThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return LegacyIdleClusterThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyIdleClusterThresholdCoordinator:
    """Moves legacy idle cluster thresholds through their life cycle and keeps a journal of what it did."""

    store: LegacyIdleClusterThresholdStore
    validator: LegacyIdleClusterThresholdValidator
    clock: Clock
    journal: list[str]
    engine: LegacyIdleClusterThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyIdleClusterThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyIdleClusterThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster threshold {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_idle_cluster_threshold_coordinator(
    store: LegacyIdleClusterThresholdStore,
    clock: Clock,
    flags: Registry,
) -> LegacyIdleClusterThresholdCoordinator:
    return LegacyIdleClusterThresholdCoordinator(
        store=store,
        validator=default_legacy_idle_cluster_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_idle_cluster_threshold_engine(flags),
    )


def legacy_idle_cluster_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def legacy_idle_cluster_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
