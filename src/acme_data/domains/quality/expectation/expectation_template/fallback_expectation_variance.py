"""Fallback expectation variances: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackExpectationVarianceStatus(StrEnum):
    """Where a fallback expectation variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackExpectationVariance:
    """A fallback expectation variance as the expectation team keeps it."""

    code: str
    label: str
    duration_minutes: int
    capacity: int
    discount: float
    partition: str
    name: str
    status: FallbackExpectationVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExpectationVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackExpectationVarianceStatus) -> bool:
        match self.status:
            case FallbackExpectationVarianceStatus.IDLE:
                match next_:
                    case FallbackExpectationVarianceStatus.WARMING:
                        return True
                return False
            case FallbackExpectationVarianceStatus.WARMING:
                return next_ == FallbackExpectationVarianceStatus.DRAINING or next_ == FallbackExpectationVarianceStatus.STOPPED
            case FallbackExpectationVarianceStatus.READY:
                match next_:
                    case FallbackExpectationVarianceStatus.DRAINING:
                        return True
                return False
            case FallbackExpectationVarianceStatus.DRAINING:
                return next_ == FallbackExpectationVarianceStatus.STOPPED
        return False

    def move_to(self, next_: FallbackExpectationVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback expectation variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.capacity) - self.discount, 2)

    def copy(self) -> FallbackExpectationVariance:
        return FallbackExpectationVariance(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            discount=self.discount,
            partition=self.partition,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_expectation_variance(code: str, label: str) -> FallbackExpectationVariance:
    """Starts a fallback expectation variance in status idle."""
    return FallbackExpectationVariance(
        code=code,
        label=label,
        duration_minutes=0,
        capacity=0,
        discount=0.0,
        partition="",
        name="",
        status=FallbackExpectationVarianceStatus.IDLE,
    )


class FallbackExpectationVarianceRule(Protocol):
    """A rule a fallback expectation variance must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExpectationVariance) -> list[str]: ...


@dataclass
class FallbackExpectationVarianceRequiredNameRule:
    message: str

    def check(self, item: FallbackExpectationVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExpectationVarianceRequiredPartitionRule:
    message: str

    def check(self, item: FallbackExpectationVariance) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExpectationVarianceCapacityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackExpectationVariance) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackExpectationVariancePartitionLengthRule:
    max_length: int

    def check(self, item: FallbackExpectationVariance) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExpectationVarianceCodePrefixRule:
    prefix: str

    def check(self, item: FallbackExpectationVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackExpectationVarianceLabelLengthRule:
    max_length: int

    def check(self, item: FallbackExpectationVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExpectationVarianceValidator:
    """Runs every rule of a fallback expectation variance."""

    rules: list[FallbackExpectationVarianceRule]

    def validate(self, item: FallbackExpectationVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackExpectationVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExpectationVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_expectation_variance_validator() -> FallbackExpectationVarianceValidator:
    return FallbackExpectationVarianceValidator(
        rules=[FallbackExpectationVarianceRequiredNameRule(message="fallback expectation variance needs this field"), FallbackExpectationVarianceRequiredPartitionRule(message="fallback expectation variance needs an entry"), FallbackExpectationVarianceCapacityRangeRule(min=16, max=1000), FallbackExpectationVariancePartitionLengthRule(max_length=86400), FallbackExpectationVarianceCodePrefixRule(prefix="Q"), FallbackExpectationVarianceLabelLengthRule(max_length=3600)],
    )


class FallbackExpectationVarianceStore(Protocol):
    """Keeps fallback expectation variances by code."""

    def find(self, code: str) -> FallbackExpectationVariance | None: ...

    def save(self, item: FallbackExpectationVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExpectationVariance]: ...


@dataclass
class MemoryFallbackExpectationVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExpectationVariance]
    order: list[str]

    def find(self, code: str) -> FallbackExpectationVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExpectationVariance) -> None:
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

    def list(self) -> list[FallbackExpectationVariance]:
        out: list[FallbackExpectationVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_expectation_variance_store() -> FallbackExpectationVarianceStore:
    return MemoryFallbackExpectationVarianceStore(items={}, order=[])


@dataclass
class CachedFallbackExpectationVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExpectationVarianceStore
    entries: dict[str, FallbackExpectationVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExpectationVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExpectationVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExpectationVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExpectationVariance]:
        return self.inner.list()


def new_cached_fallback_expectation_variance_store(
    inner: MemoryFallbackExpectationVarianceStore,
    ttl: int,
    clock: Clock,
) -> FallbackExpectationVarianceStore:
    return CachedFallbackExpectationVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExpectationVarianceQuery:
    """Selects fallback expectation variances. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExpectationVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExpectationVariance]) -> list[FallbackExpectationVariance]:
        matched: list[FallbackExpectationVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_expectation_variances(
    store: FallbackExpectationVarianceStore,
    query: FallbackExpectationVarianceQuery,
) -> list[FallbackExpectationVariance]:
    return query.apply(store.list())


class FallbackExpectationVarianceModifier(Protocol):
    """One step of the fallback expectation variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExpectationVariance, value: float) -> float: ...


@dataclass
class LabelFallbackExpectationVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackExpectationVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedFallbackExpectationVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackExpectationVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackExpectationVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackExpectationVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFallbackExpectationVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackExpectationVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentFallbackExpectationVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackExpectationVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackExpectationVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackExpectationVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackExpectationVarianceEngine:
    """Runs the fallback expectation variance steps in order and keeps a trace of each."""

    steps: list[FallbackExpectationVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackExpectationVariance) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackExpectationVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_expectation_variance_engine(flags: Registry) -> FallbackExpectationVarianceEngine:
    return FallbackExpectationVarianceEngine(
        steps=[LabelFallbackExpectationVarianceAdjuster(factors={"west": 1.25, "east": 0.86, "retail": 0.99}), FlaggedFallbackExpectationVarianceAdjuster(flags=flags, flag="fallback-expectation-variance-scheduled", percent=3.0), TieredFallbackExpectationVarianceAdjuster(bounds=[814.0, 963.0, 8412.0], rates=[0.86, 0.88, 1.0]), MinimumFallbackExpectationVarianceAdjuster(minimum=7.5), PercentFallbackExpectationVarianceAdjuster(percent=-12.9), CapFallbackExpectationVarianceAdjuster(cap=42629.0)],
        trace=[],
        floor=1.9,
        ceiling=29888.2,
    )


@dataclass
class FallbackExpectationVarianceReport:
    """Totals of fallback expectation variances by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_fallback_expectation_variance_report(
    title: str,
    items: list[FallbackExpectationVariance],
    clock: Clock,
) -> FallbackExpectationVarianceReport:
    groups: dict[str, list[FallbackExpectationVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackExpectationVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return FallbackExpectationVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackExpectationVarianceWorkflow:
    """Moves fallback expectation variances through their life cycle and keeps a journal of what it did."""

    store: FallbackExpectationVarianceStore
    validator: FallbackExpectationVarianceValidator
    clock: Clock
    journal: list[str]
    engine: FallbackExpectationVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback expectation variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackExpectationVarianceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback expectation variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackExpectationVarianceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback expectation variance {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_fallback_expectation_variance_workflow(
    store: FallbackExpectationVarianceStore,
    clock: Clock,
    flags: Registry,
) -> FallbackExpectationVarianceWorkflow:
    return FallbackExpectationVarianceWorkflow(
        store=store,
        validator=default_fallback_expectation_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_expectation_variance_engine(flags),
    )


def normalize_fallback_expectation_variance_code(code: str) -> str:
    """Puts a fallback expectation variance code in its canonical FEV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FEV-"):
        return clean
    return f"FEV-{clean.replace(' ', '-')}"


def probe_fallback_expectation_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-expectation-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_expectation_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_fallback_expectation_variance(score: float) -> str:
    """Names the band a fallback expectation variance score falls in."""
    if score < 33.3:
        return "elevated"
    if score < 37.8:
        return "minimal"
    if score < 71.5:
        return "ok"
    return "critical"
