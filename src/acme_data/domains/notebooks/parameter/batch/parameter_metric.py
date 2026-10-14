"""Parameter metrics: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ParameterMetricStatus(StrEnum):
    """Where a parameter metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterMetric:
    """A parameter metric. Its code is unique within a tenant."""

    code: str
    name: str
    version: int
    starts_at: int
    drift: float
    cost: float
    feature_name: str
    status: ParameterMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterMetricStatus) -> bool:
        match self.status:
            case ParameterMetricStatus.REQUESTED:
                match next_:
                    case ParameterMetricStatus.GRANTED:
                        return True
                return False
            case ParameterMetricStatus.GRANTED:
                match next_:
                    case ParameterMetricStatus.EXPIRED:
                        return True
                return False
            case ParameterMetricStatus.REVOKED:
                match next_:
                    case ParameterMetricStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'parameter metric'} {self.code}"

    def projected_value(self) -> float:
        return round(self.cost + float(self.starts_at), 2)

    def copy(self) -> ParameterMetric:
        return ParameterMetric(
            code=self.code,
            name=self.name,
            version=self.version,
            starts_at=self.starts_at,
            drift=self.drift,
            cost=self.cost,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_parameter_metric(code: str, name: str) -> ParameterMetric:
    """Starts a parameter metric in status requested."""
    return ParameterMetric(
        code=code,
        name=name,
        version=0,
        starts_at=0,
        drift=0.0,
        cost=0.0,
        feature_name="",
        status=ParameterMetricStatus.REQUESTED,
    )


class ParameterMetricRule(Protocol):
    """A rule a parameter metric must pass. Check returns its problems, or none."""

    def check(self, item: ParameterMetric) -> list[str]: ...


@dataclass
class ParameterMetricCostRangeRule:
    min: float
    max: float

    def check(self, item: ParameterMetric) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ParameterMetricStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ParameterMetric) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ParameterMetricVersionRangeRule:
    min: int
    max: int

    def check(self, item: ParameterMetric) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterMetricRequiredFeatureNameRule:
    message: str

    def check(self, item: ParameterMetric) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterMetricFeatureNameLengthRule:
    max_length: int

    def check(self, item: ParameterMetric) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterMetricAllowedNameRule:
    allowed: list[str]

    def check(self, item: ParameterMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class ParameterMetricValidator:
    """Runs every rule of a parameter metric."""

    rules: list[ParameterMetricRule]

    def validate(self, item: ParameterMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_metric_validator() -> ParameterMetricValidator:
    return ParameterMetricValidator(
        rules=[ParameterMetricCostRangeRule(min=6.8, max=4245.8), ParameterMetricStartsAtRangeRule(min=120, max=120), ParameterMetricVersionRangeRule(min=120, max=1000), ParameterMetricRequiredFeatureNameRule(message="parameter metric needs a value"), ParameterMetricFeatureNameLengthRule(max_length=120), ParameterMetricAllowedNameRule(allowed=["global", "manual", "tiered"])],
    )


class ParameterMetricStore(Protocol):
    """Keeps parameter metrics by code."""

    def find(self, code: str) -> ParameterMetric | None: ...

    def save(self, item: ParameterMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterMetric]: ...


@dataclass
class MemoryParameterMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterMetric]
    order: list[str]

    def find(self, code: str) -> ParameterMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterMetric) -> None:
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

    def list(self) -> list[ParameterMetric]:
        out: list[ParameterMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_metric_store() -> ParameterMetricStore:
    return MemoryParameterMetricStore(items={}, order=[])


@dataclass
class CachedParameterMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterMetricStore
    entries: dict[str, ParameterMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterMetric]:
        return self.inner.list()


def new_cached_parameter_metric_store(
    inner: MemoryParameterMetricStore,
    ttl: int,
    clock: Clock,
) -> ParameterMetricStore:
    return CachedParameterMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterMetricQuery:
    """Selects parameter metrics. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterMetric]) -> list[ParameterMetric]:
        matched: list[ParameterMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_metrics(store: ParameterMetricStore, query: ParameterMetricQuery) -> list[ParameterMetric]:
    return query.apply(store.list())


class ParameterMetricFactor(Protocol):
    """One step of the parameter metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterMetric, value: float) -> float: ...


@dataclass
class CapParameterMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingParameterMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredParameterMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ParameterMetricEngine:
    """Runs the parameter metric steps in order and keeps a trace of each."""

    steps: list[ParameterMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ParameterMetric) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_parameter_metric_engine() -> ParameterMetricEngine:
    return ParameterMetricEngine(
        steps=[CapParameterMetricAdjuster(cap=23665.0), RoundingParameterMetricAdjuster(step=0.1), TieredParameterMetricAdjuster(bounds=[4799.0, 7417.0, 9047.0, 9378.0], rates=[0.83, 0.83, 0.8, 0.97])],
        trace=[],
        floor=1.7,
        ceiling=89438.7,
    )


@dataclass
class ParameterMetricReport:
    """Totals of parameter metrics by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_parameter_metric_report(title: str, items: list[ParameterMetric], clock: Clock) -> ParameterMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ParameterMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterMetricDesk:
    """Moves parameter metrics through their life cycle and keeps a journal of what it did."""

    store: ParameterMetricStore
    validator: ParameterMetricValidator
    clock: Clock
    journal: list[str]
    engine: ParameterMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterMetricStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterMetricStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter metric {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_parameter_metric_desk(store: ParameterMetricStore, clock: Clock) -> ParameterMetricDesk:
    return ParameterMetricDesk(
        store=store,
        validator=default_parameter_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_metric_engine(),
    )


def merge_parameter_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def parameter_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2129.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2129.0:
            break
        spent += amount
        accepted += 1
    return accepted


def parameter_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
