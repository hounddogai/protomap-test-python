"""Analysis rollups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class AnalysisRollupStatus(StrEnum):
    """Where a analysis rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AnalysisRollup:
    """A analysis rollup. Its code is unique within a tenant."""

    code: str
    label: str
    currency: str
    freshness_hours: int
    feature_name: str
    title: str
    status: AnalysisRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisRollupStatus) -> bool:
        match self.status:
            case AnalysisRollupStatus.CREATED:
                match next_:
                    case AnalysisRollupStatus.RETIRED:
                        return True
                return False
            case AnalysisRollupStatus.VALIDATED:
                return next_ == AnalysisRollupStatus.PUBLISHED or next_ == AnalysisRollupStatus.RETIRED
            case AnalysisRollupStatus.PUBLISHED:
                match next_:
                    case AnalysisRollupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> AnalysisRollup:
        return AnalysisRollup(
            code=self.code,
            label=self.label,
            currency=self.currency,
            freshness_hours=self.freshness_hours,
            feature_name=self.feature_name,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_analysis_rollup(code: str, label: str) -> AnalysisRollup:
    """Starts a analysis rollup in status created."""
    return AnalysisRollup(
        code=code,
        label=label,
        currency="",
        freshness_hours=0,
        feature_name="",
        title="",
        status=AnalysisRollupStatus.CREATED,
    )


class AnalysisRollupRule(Protocol):
    """A rule a analysis rollup must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisRollup) -> list[str]: ...


@dataclass
class AnalysisRollupRequiredCodeRule:
    message: str

    def check(self, item: AnalysisRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisRollupRequiredLabelRule:
    message: str

    def check(self, item: AnalysisRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisRollupCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisRollupFeatureNameLengthRule:
    max_length: int

    def check(self, item: AnalysisRollup) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisRollupValidator:
    """Runs every rule of a analysis rollup."""

    rules: list[AnalysisRollupRule]

    def validate(self, item: AnalysisRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_rollup_validator() -> AnalysisRollupValidator:
    return AnalysisRollupValidator(
        rules=[AnalysisRollupRequiredCodeRule(message="analysis rollup needs an entry"), AnalysisRollupRequiredLabelRule(message="analysis rollup needs a value"), AnalysisRollupCodePrefixRule(prefix="OPS"), AnalysisRollupFeatureNameLengthRule(max_length=255)],
    )


class AnalysisRollupStore(Protocol):
    """Keeps analysis rollups by code."""

    def find(self, code: str) -> AnalysisRollup | None: ...

    def save(self, item: AnalysisRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisRollup]: ...


@dataclass
class MemoryAnalysisRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisRollup]
    order: list[str]

    def find(self, code: str) -> AnalysisRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisRollup) -> None:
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

    def list(self) -> list[AnalysisRollup]:
        out: list[AnalysisRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_rollup_store() -> AnalysisRollupStore:
    return MemoryAnalysisRollupStore(items={}, order=[])


@dataclass
class CachedAnalysisRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisRollupStore
    entries: dict[str, AnalysisRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisRollup]:
        return self.inner.list()


def new_cached_analysis_rollup_store(
    inner: MemoryAnalysisRollupStore,
    ttl: int,
    clock: Clock,
) -> AnalysisRollupStore:
    return CachedAnalysisRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisRollupQuery:
    """Selects analysis rollups. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisRollup]) -> list[AnalysisRollup]:
        matched: list[AnalysisRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_rollups(store: AnalysisRollupStore, query: AnalysisRollupQuery) -> list[AnalysisRollup]:
    return query.apply(store.list())


class AnalysisRollupStep(Protocol):
    """One step of the analysis rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisRollup, value: float) -> float: ...


@dataclass
class TieredAnalysisRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAnalysisRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AnalysisRollupFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: AnalysisRollup, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class AnalysisRollupEngine:
    """Runs the analysis rollup steps in order and keeps a trace of each."""

    steps: list[AnalysisRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisRollup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_rollup_engine() -> AnalysisRollupEngine:
    return AnalysisRollupEngine(
        steps=[TieredAnalysisRollupAdjuster(bounds=[5378.0, 6143.0, 6308.0, 9470.0], rates=[1.03, 1.16, 0.93, 1.07]), CapAnalysisRollupAdjuster(cap=8053.0), AnalysisRollupFreshnessHoursOffsetAdjuster(weight=1.3)],
        trace=[],
        floor=3.8,
        ceiling=41450.9,
    )


def analysis_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47997.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47997.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_analysis_rollup(score: float) -> str:
    """Names the band a analysis rollup score falls in."""
    if score < 5.9:
        return "medium"
    if score < 27.1:
        return "critical"
    return "high"
