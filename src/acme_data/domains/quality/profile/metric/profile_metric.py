"""Profile metrics: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ProfileMetricStatus(StrEnum):
    """Where a profile metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ProfileMetric:
    """A profile metric. Its code is unique within a tenant."""

    code: str
    name: str
    threshold: float
    timezone: str
    rate: float
    ceiling: float
    status: ProfileMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ProfileMetricStatus) -> bool:
        match self.status:
            case ProfileMetricStatus.IDLE:
                match next_:
                    case ProfileMetricStatus.STOPPED:
                        return True
                return False
            case ProfileMetricStatus.WARMING:
                match next_:
                    case ProfileMetricStatus.READY | ProfileMetricStatus.DRAINING:
                        return True
                return False
            case ProfileMetricStatus.READY:
                match next_:
                    case ProfileMetricStatus.DRAINING | ProfileMetricStatus.STOPPED:
                        return True
                return False
            case ProfileMetricStatus.DRAINING:
                return next_ == ProfileMetricStatus.STOPPED
        return False

    def move_to(self, next_: ProfileMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'profile metric'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.rate - self.threshold, 2)

    def copy(self) -> ProfileMetric:
        return ProfileMetric(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            timezone=self.timezone,
            rate=self.rate,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_profile_metric(code: str, name: str) -> ProfileMetric:
    """Starts a profile metric in status idle."""
    return ProfileMetric(
        code=code,
        name=name,
        threshold=0.0,
        timezone="",
        rate=0.0,
        ceiling=0.0,
        status=ProfileMetricStatus.IDLE,
    )


class ProfileMetricRule(Protocol):
    """A rule a profile metric must pass. Check returns its problems, or none."""

    def check(self, item: ProfileMetric) -> list[str]: ...


@dataclass
class ProfileMetricAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: ProfileMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is missing"]
        return []


@dataclass
class ProfileMetricRateRangeRule:
    min: float
    max: float

    def check(self, item: ProfileMetric) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ProfileMetricRequiredNameRule:
    message: str

    def check(self, item: ProfileMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileMetricRequiredTimezoneRule:
    message: str

    def check(self, item: ProfileMetric) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileMetricCodePrefixRule:
    prefix: str

    def check(self, item: ProfileMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileMetricValidator:
    """Runs every rule of a profile metric."""

    rules: list[ProfileMetricRule]

    def validate(self, item: ProfileMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_metric_validator() -> ProfileMetricValidator:
    return ProfileMetricValidator(
        rules=[ProfileMetricAllowedTimezoneRule(allowed=["strict", "adaptive", "batched"]), ProfileMetricRateRangeRule(min=5.7, max=586.7), ProfileMetricRequiredNameRule(message="profile metric needs this field"), ProfileMetricRequiredTimezoneRule(message="profile metric needs a value"), ProfileMetricCodePrefixRule(prefix="REF")],
    )


class ProfileMetricStore(Protocol):
    """Keeps profile metrics by code."""

    def find(self, code: str) -> ProfileMetric | None: ...

    def save(self, item: ProfileMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileMetric]: ...


@dataclass
class MemoryProfileMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileMetric]
    order: list[str]

    def find(self, code: str) -> ProfileMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileMetric) -> None:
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

    def list(self) -> list[ProfileMetric]:
        out: list[ProfileMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_metric_store() -> ProfileMetricStore:
    return MemoryProfileMetricStore(items={}, order=[])


@dataclass
class CachedProfileMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileMetricStore
    entries: dict[str, ProfileMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileMetric]:
        return self.inner.list()


def new_cached_profile_metric_store(inner: MemoryProfileMetricStore, ttl: int, clock: Clock) -> ProfileMetricStore:
    return CachedProfileMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileMetricQuery:
    """Selects profile metrics. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileMetric]) -> list[ProfileMetric]:
        matched: list[ProfileMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_metrics(store: ProfileMetricStore, query: ProfileMetricQuery) -> list[ProfileMetric]:
    return query.apply(store.list())


class ProfileMetricStep(Protocol):
    """One step of the profile metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileMetric, value: float) -> float: ...


@dataclass
class MinimumProfileMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredProfileMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentProfileMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfileMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameProfileMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ProfileMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ProfileMetricEngine:
    """Runs the profile metric steps in order and keeps a trace of each."""

    steps: list[ProfileMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ProfileMetric) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_profile_metric_engine() -> ProfileMetricEngine:
    return ProfileMetricEngine(
        steps=[MinimumProfileMetricAdjuster(minimum=45.8), TieredProfileMetricAdjuster(bounds=[1713.0, 6440.0], rates=[1.1, 0.9]), PercentProfileMetricAdjuster(percent=12.6), NameProfileMetricAdjuster(factors={"retail": 0.79, "west": 1.21, "central": 1.31})],
        trace=[],
        floor=0.6,
        ceiling=39739.4,
    )


@dataclass
class ProfileMetricView:
    """How screens and exports show a profile metric."""

    code: str
    name: str
    threshold: str
    timezone_text: str
    rate_text: str
    ceiling: str
    status_label: str


def to_profile_metric_view(item: ProfileMetric) -> ProfileMetricView:
    return ProfileMetricView(
        code=item.code,
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        timezone_text=item.timezone,
        rate_text=format(item.rate, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_profile_metric_views(items: list[ProfileMetric]) -> list[ProfileMetricView]:
    views: list[ProfileMetricView] = []
    for item in items:
        views.append(to_profile_metric_view(item))
    return views


def sum_profile_metric_view(view: ProfileMetricView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_rate = float(view.rate_text)
    parsed_ceiling = float(view.ceiling)
    return parsed_threshold + parsed_rate + parsed_ceiling


@dataclass
class ProfileMetricCoordinator:
    """Moves profile metrics through their life cycle and keeps a journal of what it did."""

    store: ProfileMetricStore
    validator: ProfileMetricValidator
    clock: Clock
    journal: list[str]
    engine: ProfileMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile metric {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_profile_metric_coordinator(store: ProfileMetricStore, clock: Clock) -> ProfileMetricCoordinator:
    return ProfileMetricCoordinator(
        store=store,
        validator=default_profile_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_metric_engine(),
    )


def normalize_profile_metric_code(code: str) -> str:
    """Puts a profile metric code in its canonical PM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PM-"):
        return clean
    return f"PM-{clean.replace(' ', '-')}"


def profile_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_profile_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def profile_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59352.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59352.0:
            break
        spent += amount
        accepted += 1
    return accepted
