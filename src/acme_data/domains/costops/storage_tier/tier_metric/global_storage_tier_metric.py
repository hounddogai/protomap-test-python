"""Global storage tier metrics: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class GlobalStorageTierMetricStatus(StrEnum):
    """Where a global storage tier metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalStorageTierMetric:
    """One global storage tier metric, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    country: str
    margin: float
    status: GlobalStorageTierMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalStorageTierMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalStorageTierMetricStatus) -> bool:
        match self.status:
            case GlobalStorageTierMetricStatus.PROPOSED:
                match next_:
                    case GlobalStorageTierMetricStatus.APPROVED:
                        return True
                return False
            case GlobalStorageTierMetricStatus.APPROVED:
                return next_ == GlobalStorageTierMetricStatus.REJECTED or next_ == GlobalStorageTierMetricStatus.WITHDRAWN
            case GlobalStorageTierMetricStatus.REJECTED:
                return next_ == GlobalStorageTierMetricStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalStorageTierMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global storage tier metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> GlobalStorageTierMetric:
        return GlobalStorageTierMetric(
            code=self.code,
            title=self.title,
            label=self.label,
            country=self.country,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_storage_tier_metric(code: str, title: str) -> GlobalStorageTierMetric:
    """Starts a global storage tier metric in status proposed."""
    return GlobalStorageTierMetric(
        code=code,
        title=title,
        label="",
        country="",
        margin=0.0,
        status=GlobalStorageTierMetricStatus.PROPOSED,
    )


class GlobalStorageTierMetricRule(Protocol):
    """A rule a global storage tier metric must pass. Check returns its problems, or none."""

    def check(self, item: GlobalStorageTierMetric) -> list[str]: ...


@dataclass
class GlobalStorageTierMetricRequiredLabelRule:
    message: str

    def check(self, item: GlobalStorageTierMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalStorageTierMetricLabelLengthRule:
    max_length: int

    def check(self, item: GlobalStorageTierMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalStorageTierMetricMarginRangeRule:
    min: float
    max: float

    def check(self, item: GlobalStorageTierMetric) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalStorageTierMetricCodeLengthRule:
    max_length: int

    def check(self, item: GlobalStorageTierMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalStorageTierMetricRequiredCodeRule:
    message: str

    def check(self, item: GlobalStorageTierMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalStorageTierMetricValidator:
    """Runs every rule of a global storage tier metric."""

    rules: list[GlobalStorageTierMetricRule]

    def validate(self, item: GlobalStorageTierMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalStorageTierMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalStorageTierMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_storage_tier_metric_validator() -> GlobalStorageTierMetricValidator:
    return GlobalStorageTierMetricValidator(
        rules=[GlobalStorageTierMetricRequiredLabelRule(message="global storage tier metric needs a value"), GlobalStorageTierMetricLabelLengthRule(max_length=16), GlobalStorageTierMetricMarginRangeRule(min=3.1, max=4286.6), GlobalStorageTierMetricCodeLengthRule(max_length=255), GlobalStorageTierMetricRequiredCodeRule(message="global storage tier metric needs this field")],
    )


class GlobalStorageTierMetricStore(Protocol):
    """Keeps global storage tier metrics by code."""

    def find(self, code: str) -> GlobalStorageTierMetric | None: ...

    def save(self, item: GlobalStorageTierMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalStorageTierMetric]: ...


@dataclass
class MemoryGlobalStorageTierMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalStorageTierMetric]
    order: list[str]

    def find(self, code: str) -> GlobalStorageTierMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalStorageTierMetric) -> None:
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

    def list(self) -> list[GlobalStorageTierMetric]:
        out: list[GlobalStorageTierMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_storage_tier_metric_store() -> GlobalStorageTierMetricStore:
    return MemoryGlobalStorageTierMetricStore(items={}, order=[])


@dataclass
class CachedGlobalStorageTierMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalStorageTierMetricStore
    entries: dict[str, GlobalStorageTierMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalStorageTierMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalStorageTierMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalStorageTierMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalStorageTierMetric]:
        return self.inner.list()


def new_cached_global_storage_tier_metric_store(
    inner: MemoryGlobalStorageTierMetricStore,
    ttl: int,
    clock: Clock,
) -> GlobalStorageTierMetricStore:
    return CachedGlobalStorageTierMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalStorageTierMetricQuery:
    """Selects global storage tier metrics. Empty fields match all."""

    country: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalStorageTierMetric) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalStorageTierMetric]) -> list[GlobalStorageTierMetric]:
        matched: list[GlobalStorageTierMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_storage_tier_metrics(
    store: GlobalStorageTierMetricStore,
    query: GlobalStorageTierMetricQuery,
) -> list[GlobalStorageTierMetric]:
    return query.apply(store.list())


class GlobalStorageTierMetricFactor(Protocol):
    """One step of the global storage tier metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalStorageTierMetric, value: float) -> float: ...


@dataclass
class CountryGlobalStorageTierMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GlobalStorageTierMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalStorageTierMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalStorageTierMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalStorageTierMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalStorageTierMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalStorageTierMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalStorageTierMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalStorageTierMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalStorageTierMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalStorageTierMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalStorageTierMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalStorageTierMetricEngine:
    """Runs the global storage tier metric steps in order and keeps a trace of each."""

    steps: list[GlobalStorageTierMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalStorageTierMetric) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalStorageTierMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_storage_tier_metric_engine(flags: Registry) -> GlobalStorageTierMetricEngine:
    return GlobalStorageTierMetricEngine(
        steps=[CountryGlobalStorageTierMetricAdjuster(factors={"retail": 1.23, "west": 1.05, "online": 0.93}), PercentGlobalStorageTierMetricAdjuster(percent=-12.1), CapGlobalStorageTierMetricAdjuster(cap=5020.0), FlaggedGlobalStorageTierMetricAdjuster(flags=flags, flag="global-storage-tier-metric-regional", percent=8.6), TieredGlobalStorageTierMetricAdjuster(bounds=[1697.0, 8727.0], rates=[1.16, 1.18]), MinimumGlobalStorageTierMetricAdjuster(minimum=23.5)],
        trace=[],
        floor=4.5,
        ceiling=95993.2,
    )


def global_storage_tier_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_global_storage_tier_metric_code(code: str) -> str:
    """Puts a global storage tier metric code in its canonical GSTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GSTM-"):
        return clean
    return f"GSTM-{clean.replace(' ', '-')}"


def classify_global_storage_tier_metric(score: float) -> str:
    """Names the band a global storage tier metric score falls in."""
    if score < 45.5:
        return "medium"
    if score < 50.9:
        return "minimal"
    return "ok"


def global_storage_tier_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25507.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25507.0:
            break
        spent += amount
        accepted += 1
    return accepted
