"""Global rule set forecasts: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalRuleSetForecastStatus(StrEnum):
    """Where a global rule set forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalRuleSetForecast:
    """The record of a global rule set forecast and its current status."""

    code: str
    name: str
    batch_size: int
    budget: float
    owner_id: str
    status: GlobalRuleSetForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRuleSetForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalRuleSetForecastStatus) -> bool:
        match self.status:
            case GlobalRuleSetForecastStatus.REQUESTED:
                match next_:
                    case GlobalRuleSetForecastStatus.GRANTED | GlobalRuleSetForecastStatus.EXPIRED:
                        return True
                return False
            case GlobalRuleSetForecastStatus.GRANTED:
                match next_:
                    case GlobalRuleSetForecastStatus.REVOKED | GlobalRuleSetForecastStatus.EXPIRED:
                        return True
                return False
            case GlobalRuleSetForecastStatus.REVOKED:
                match next_:
                    case GlobalRuleSetForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalRuleSetForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rule set forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global rule set forecast'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.batch_size) + self.budget, 2)

    def copy(self) -> GlobalRuleSetForecast:
        return GlobalRuleSetForecast(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            budget=self.budget,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_rule_set_forecast(code: str, name: str) -> GlobalRuleSetForecast:
    """Starts a global rule set forecast in status requested."""
    return GlobalRuleSetForecast(
        code=code,
        name=name,
        batch_size=0,
        budget=0.0,
        owner_id="",
        status=GlobalRuleSetForecastStatus.REQUESTED,
    )


class GlobalRuleSetForecastRule(Protocol):
    """A rule a global rule set forecast must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRuleSetForecast) -> list[str]: ...


@dataclass
class GlobalRuleSetForecastCodeLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetForecastOwnerIdLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetForecast) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetForecastBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: GlobalRuleSetForecast) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalRuleSetForecastNameLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetForecastValidator:
    """Runs every rule of a global rule set forecast."""

    rules: list[GlobalRuleSetForecastRule]

    def validate(self, item: GlobalRuleSetForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalRuleSetForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRuleSetForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rule_set_forecast_validator() -> GlobalRuleSetForecastValidator:
    return GlobalRuleSetForecastValidator(
        rules=[GlobalRuleSetForecastCodeLengthRule(max_length=86400), GlobalRuleSetForecastOwnerIdLengthRule(max_length=16), GlobalRuleSetForecastBatchSizeRangeRule(min=1000, max=1000), GlobalRuleSetForecastNameLengthRule(max_length=80)],
    )


class GlobalRuleSetForecastStore(Protocol):
    """Keeps global rule set forecasts by code."""

    def find(self, code: str) -> GlobalRuleSetForecast | None: ...

    def save(self, item: GlobalRuleSetForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalRuleSetForecast]: ...


@dataclass
class MemoryGlobalRuleSetForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalRuleSetForecast]
    order: list[str]

    def find(self, code: str) -> GlobalRuleSetForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalRuleSetForecast) -> None:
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

    def list(self) -> list[GlobalRuleSetForecast]:
        out: list[GlobalRuleSetForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_rule_set_forecast_store() -> GlobalRuleSetForecastStore:
    return MemoryGlobalRuleSetForecastStore(items={}, order=[])


@dataclass
class CachedGlobalRuleSetForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalRuleSetForecastStore
    entries: dict[str, GlobalRuleSetForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalRuleSetForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalRuleSetForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalRuleSetForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalRuleSetForecast]:
        return self.inner.list()


def new_cached_global_rule_set_forecast_store(
    inner: MemoryGlobalRuleSetForecastStore,
    ttl: int,
    clock: Clock,
) -> GlobalRuleSetForecastStore:
    return CachedGlobalRuleSetForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalRuleSetForecastQuery:
    """Selects global rule set forecasts. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalRuleSetForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalRuleSetForecast]) -> list[GlobalRuleSetForecast]:
        matched: list[GlobalRuleSetForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_rule_set_forecasts(
    store: GlobalRuleSetForecastStore,
    query: GlobalRuleSetForecastQuery,
) -> list[GlobalRuleSetForecast]:
    return query.apply(store.list())


class GlobalRuleSetForecastAdjuster(Protocol):
    """One step of the global rule set forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRuleSetForecast, value: float) -> float: ...


@dataclass
class MinimumGlobalRuleSetForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalRuleSetForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalRuleSetForecastBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: GlobalRuleSetForecast, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class TieredGlobalRuleSetForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalRuleSetForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalRuleSetForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalRuleSetForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalRuleSetForecastEngine:
    """Runs the global rule set forecast steps in order and keeps a trace of each."""

    steps: list[GlobalRuleSetForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalRuleSetForecast) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalRuleSetForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_rule_set_forecast_engine() -> GlobalRuleSetForecastEngine:
    return GlobalRuleSetForecastEngine(
        steps=[MinimumGlobalRuleSetForecastAdjuster(minimum=26.1), GlobalRuleSetForecastBudgetOffsetAdjuster(weight=1.9), TieredGlobalRuleSetForecastAdjuster(bounds=[1955.0, 2658.0, 4509.0, 6040.0], rates=[1.04, 1.02, 1.16, 1.1]), RoundingGlobalRuleSetForecastAdjuster(step=0.25)],
        trace=[],
        floor=0.4,
        ceiling=96295.3,
    )


@dataclass
class GlobalRuleSetForecastReport:
    """Totals of global rule set forecasts by name."""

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


def build_global_rule_set_forecast_report(
    title: str,
    items: list[GlobalRuleSetForecast],
    clock: Clock,
) -> GlobalRuleSetForecastReport:
    groups: dict[str, list[GlobalRuleSetForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalRuleSetForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return GlobalRuleSetForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalRuleSetForecastManager:
    """Moves global rule set forecasts through their life cycle and keeps a journal of what it did."""

    store: GlobalRuleSetForecastStore
    validator: GlobalRuleSetForecastValidator
    clock: Clock
    journal: list[str]
    engine: GlobalRuleSetForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalRuleSetForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalRuleSetForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set forecast {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_global_rule_set_forecast_manager(
    store: GlobalRuleSetForecastStore,
    clock: Clock,
) -> GlobalRuleSetForecastManager:
    return GlobalRuleSetForecastManager(
        store=store,
        validator=default_global_rule_set_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_global_rule_set_forecast_engine(),
    )


def global_rule_set_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_rule_set_forecast_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def global_rule_set_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_global_rule_set_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
