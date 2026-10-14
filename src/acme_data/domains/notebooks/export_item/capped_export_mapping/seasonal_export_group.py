"""Seasonal export groups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalExportGroupStatus(StrEnum):
    """Where a seasonal export group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalExportGroup:
    """One seasonal export group, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    currency: str
    region: str
    accuracy: float
    column: str
    status: SeasonalExportGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExportGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExportGroupStatus) -> bool:
        match self.status:
            case SeasonalExportGroupStatus.NEW:
                return next_ == SeasonalExportGroupStatus.RUNNING or next_ == SeasonalExportGroupStatus.FAILED
            case SeasonalExportGroupStatus.QUEUED:
                match next_:
                    case SeasonalExportGroupStatus.DONE:
                        return True
                return False
            case SeasonalExportGroupStatus.RUNNING:
                match next_:
                    case SeasonalExportGroupStatus.DONE | SeasonalExportGroupStatus.FAILED:
                        return True
                return False
            case SeasonalExportGroupStatus.DONE:
                return next_ == SeasonalExportGroupStatus.FAILED
        return False

    def move_to(self, next_: SeasonalExportGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal export group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal export group'} {self.code}"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> SeasonalExportGroup:
        return SeasonalExportGroup(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            currency=self.currency,
            region=self.region,
            accuracy=self.accuracy,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_export_group(code: str, title: str) -> SeasonalExportGroup:
    """Starts a seasonal export group in status new."""
    return SeasonalExportGroup(
        code=code,
        title=title,
        reviewer="",
        currency="",
        region="",
        accuracy=0.0,
        column="",
        status=SeasonalExportGroupStatus.NEW,
    )


class SeasonalExportGroupRule(Protocol):
    """A rule a seasonal export group must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExportGroup) -> list[str]: ...


@dataclass
class SeasonalExportGroupCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalExportGroup) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExportGroupReviewerLengthRule:
    max_length: int

    def check(self, item: SeasonalExportGroup) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExportGroupCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalExportGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalExportGroupRequiredCodeRule:
    message: str

    def check(self, item: SeasonalExportGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExportGroupRequiredCurrencyRule:
    message: str

    def check(self, item: SeasonalExportGroup) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExportGroupAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: SeasonalExportGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is unknown"]
        return []


@dataclass
class SeasonalExportGroupValidator:
    """Runs every rule of a seasonal export group."""

    rules: list[SeasonalExportGroupRule]

    def validate(self, item: SeasonalExportGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExportGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExportGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_export_group_validator() -> SeasonalExportGroupValidator:
    return SeasonalExportGroupValidator(
        rules=[SeasonalExportGroupCurrencyLengthRule(max_length=80), SeasonalExportGroupReviewerLengthRule(max_length=120), SeasonalExportGroupCodePrefixRule(prefix="ACM"), SeasonalExportGroupRequiredCodeRule(message="seasonal export group needs an entry"), SeasonalExportGroupRequiredCurrencyRule(message="seasonal export group needs a value"), SeasonalExportGroupAllowedReviewerRule(allowed=["weighted", "capped"])],
    )


class SeasonalExportGroupStore(Protocol):
    """Keeps seasonal export groups by code."""

    def find(self, code: str) -> SeasonalExportGroup | None: ...

    def save(self, item: SeasonalExportGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExportGroup]: ...


@dataclass
class MemorySeasonalExportGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExportGroup]
    order: list[str]

    def find(self, code: str) -> SeasonalExportGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExportGroup) -> None:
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

    def list(self) -> list[SeasonalExportGroup]:
        out: list[SeasonalExportGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_export_group_store() -> SeasonalExportGroupStore:
    return MemorySeasonalExportGroupStore(items={}, order=[])


@dataclass
class CachedSeasonalExportGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExportGroupStore
    entries: dict[str, SeasonalExportGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExportGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExportGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExportGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExportGroup]:
        return self.inner.list()


def new_cached_seasonal_export_group_store(
    inner: MemorySeasonalExportGroupStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExportGroupStore:
    return CachedSeasonalExportGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExportGroupQuery:
    """Selects seasonal export groups. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExportGroup) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExportGroup]) -> list[SeasonalExportGroup]:
        matched: list[SeasonalExportGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_export_groups(
    store: SeasonalExportGroupStore,
    query: SeasonalExportGroupQuery,
) -> list[SeasonalExportGroup]:
    return query.apply(store.list())


class SeasonalExportGroupFactor(Protocol):
    """One step of the seasonal export group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExportGroup, value: float) -> float: ...


@dataclass
class TieredSeasonalExportGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExportGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalExportGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalExportGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalExportGroupAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: SeasonalExportGroup, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class PercentSeasonalExportGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExportGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExportGroupEngine:
    """Runs the seasonal export group steps in order and keeps a trace of each."""

    steps: list[SeasonalExportGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalExportGroup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExportGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_export_group_engine() -> SeasonalExportGroupEngine:
    return SeasonalExportGroupEngine(
        steps=[TieredSeasonalExportGroupAdjuster(bounds=[884.0, 4998.0], rates=[1.04, 1.06]), MinimumSeasonalExportGroupAdjuster(minimum=36.4), SeasonalExportGroupAccuracyOffsetAdjuster(weight=0.61), PercentSeasonalExportGroupAdjuster(percent=17.6)],
        trace=[],
        floor=0.2,
        ceiling=30399.8,
    )


def classify_seasonal_export_group(score: float) -> str:
    """Names the band a seasonal export group score falls in."""
    if score < 14.6:
        return "elevated"
    if score < 98.3:
        return "ok"
    return "minimal"


def seasonal_export_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93036.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93036.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_export_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def seasonal_export_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
