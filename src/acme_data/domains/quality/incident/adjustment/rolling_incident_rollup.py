"""Rolling incident rollups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class RollingIncidentRollupStatus(StrEnum):
    """Where a rolling incident rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingIncidentRollup:
    """The record of a rolling incident rollup and its current status."""

    code: str
    label: str
    drift: float
    unit: str
    bytes_scanned: int
    currency: str
    channel: str
    margin: float
    limit: int
    batch_size: int
    reviewer: str
    status: RollingIncidentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingIncidentRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingIncidentRollupStatus) -> bool:
        match self.status:
            case RollingIncidentRollupStatus.OPEN:
                return next_ == RollingIncidentRollupStatus.RESOLVED
            case RollingIncidentRollupStatus.IN_REVIEW:
                match next_:
                    case RollingIncidentRollupStatus.RESOLVED | RollingIncidentRollupStatus.REOPENED:
                        return True
                return False
            case RollingIncidentRollupStatus.RESOLVED:
                return next_ == RollingIncidentRollupStatus.ARCHIVED
            case RollingIncidentRollupStatus.REOPENED:
                return next_ == RollingIncidentRollupStatus.ARCHIVED
        return False

    def move_to(self, next_: RollingIncidentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling incident rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(float(self.bytes_scanned) * self.margin, 2)

    def copy(self) -> RollingIncidentRollup:
        return RollingIncidentRollup(
            code=self.code,
            label=self.label,
            drift=self.drift,
            unit=self.unit,
            bytes_scanned=self.bytes_scanned,
            currency=self.currency,
            channel=self.channel,
            margin=self.margin,
            limit=self.limit,
            batch_size=self.batch_size,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rolling_incident_rollup(code: str, label: str) -> RollingIncidentRollup:
    """Starts a rolling incident rollup in status open."""
    return RollingIncidentRollup(
        code=code,
        label=label,
        drift=0.0,
        unit="",
        bytes_scanned=0,
        currency="",
        channel="",
        margin=0.0,
        limit=0,
        batch_size=0,
        reviewer="",
        status=RollingIncidentRollupStatus.OPEN,
    )


class RollingIncidentRollupRule(Protocol):
    """A rule a rolling incident rollup must pass. Check returns its problems, or none."""

    def check(self, item: RollingIncidentRollup) -> list[str]: ...


@dataclass
class RollingIncidentRollupRequiredCurrencyRule:
    message: str

    def check(self, item: RollingIncidentRollup) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingIncidentRollupRequiredCodeRule:
    message: str

    def check(self, item: RollingIncidentRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingIncidentRollupCodeLengthRule:
    max_length: int

    def check(self, item: RollingIncidentRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIncidentRollupUnitLengthRule:
    max_length: int

    def check(self, item: RollingIncidentRollup) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIncidentRollupRequiredUnitRule:
    message: str

    def check(self, item: RollingIncidentRollup) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingIncidentRollupCurrencyLengthRule:
    max_length: int

    def check(self, item: RollingIncidentRollup) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIncidentRollupValidator:
    """Runs every rule of a rolling incident rollup."""

    rules: list[RollingIncidentRollupRule]

    def validate(self, item: RollingIncidentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingIncidentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingIncidentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_incident_rollup_validator() -> RollingIncidentRollupValidator:
    return RollingIncidentRollupValidator(
        rules=[RollingIncidentRollupRequiredCurrencyRule(message="rolling incident rollup needs an entry"), RollingIncidentRollupRequiredCodeRule(message="rolling incident rollup needs a value"), RollingIncidentRollupCodeLengthRule(max_length=255), RollingIncidentRollupUnitLengthRule(max_length=86400), RollingIncidentRollupRequiredUnitRule(message="rolling incident rollup needs a value"), RollingIncidentRollupCurrencyLengthRule(max_length=86400)],
    )


class RollingIncidentRollupStore(Protocol):
    """Keeps rolling incident rollups by code."""

    def find(self, code: str) -> RollingIncidentRollup | None: ...

    def save(self, item: RollingIncidentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingIncidentRollup]: ...


@dataclass
class MemoryRollingIncidentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingIncidentRollup]
    order: list[str]

    def find(self, code: str) -> RollingIncidentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingIncidentRollup) -> None:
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

    def list(self) -> list[RollingIncidentRollup]:
        out: list[RollingIncidentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_incident_rollup_store() -> RollingIncidentRollupStore:
    return MemoryRollingIncidentRollupStore(items={}, order=[])


@dataclass
class CachedRollingIncidentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingIncidentRollupStore
    entries: dict[str, RollingIncidentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingIncidentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingIncidentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingIncidentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingIncidentRollup]:
        return self.inner.list()


def new_cached_rolling_incident_rollup_store(
    inner: MemoryRollingIncidentRollupStore,
    ttl: int,
    clock: Clock,
) -> RollingIncidentRollupStore:
    return CachedRollingIncidentRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingIncidentRollupQuery:
    """Selects rolling incident rollups. Empty fields match all."""

    unit: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingIncidentRollup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingIncidentRollup]) -> list[RollingIncidentRollup]:
        matched: list[RollingIncidentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_incident_rollups(
    store: RollingIncidentRollupStore,
    query: RollingIncidentRollupQuery,
) -> list[RollingIncidentRollup]:
    return query.apply(store.list())


class RollingIncidentRollupFactor(Protocol):
    """One step of the rolling incident rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingIncidentRollup, value: float) -> float: ...


@dataclass
class PercentRollingIncidentRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingIncidentRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingIncidentRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingIncidentRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingIncidentRollupLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: RollingIncidentRollup, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class RollingIncidentRollupEngine:
    """Runs the rolling incident rollup steps in order and keeps a trace of each."""

    steps: list[RollingIncidentRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingIncidentRollup) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingIncidentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_incident_rollup_engine() -> RollingIncidentRollupEngine:
    return RollingIncidentRollupEngine(
        steps=[PercentRollingIncidentRollupAdjuster(percent=-8.7), MinimumRollingIncidentRollupAdjuster(minimum=31.9), RollingIncidentRollupLimitOffsetAdjuster(weight=0.64)],
        trace=[],
        floor=3.0,
        ceiling=71226.6,
    )


def rolling_incident_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87439.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87439.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_incident_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
