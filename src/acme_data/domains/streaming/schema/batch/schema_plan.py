"""Schema plans: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.forecast.default_schema_tier import default_schema_tier_weight
from acme_data.domains.streaming.schema.forecast.tiered_schema_forecast import TieredSchemaForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaPlanStatus(StrEnum):
    """Where a schema plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SchemaPlan:
    """A schema plan as the schema team keeps it."""

    code: str
    label: str
    created_at: int
    reviewer: str
    threshold: float
    segment: str
    timezone: str
    channel: str
    status: SchemaPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaPlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SchemaPlanStatus) -> bool:
        match self.status:
            case SchemaPlanStatus.IDLE:
                match next_:
                    case SchemaPlanStatus.READY | SchemaPlanStatus.DRAINING:
                        return True
                return False
            case SchemaPlanStatus.WARMING:
                return next_ == SchemaPlanStatus.READY or next_ == SchemaPlanStatus.STOPPED
            case SchemaPlanStatus.READY:
                match next_:
                    case SchemaPlanStatus.DRAINING | SchemaPlanStatus.STOPPED:
                        return True
                return False
            case SchemaPlanStatus.DRAINING:
                match next_:
                    case SchemaPlanStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(float(self.created_at) + self.threshold, 2)

    def copy(self) -> SchemaPlan:
        return SchemaPlan(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            reviewer=self.reviewer,
            threshold=self.threshold,
            segment=self.segment,
            timezone=self.timezone,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_schema_plan(code: str, label: str) -> SchemaPlan:
    """Starts a schema plan in status idle."""
    return SchemaPlan(
        code=code,
        label=label,
        created_at=0,
        reviewer="",
        threshold=0.0,
        segment="",
        timezone="",
        channel="",
        status=SchemaPlanStatus.IDLE,
    )


class SchemaPlanRule(Protocol):
    """A rule a schema plan must pass. Check returns its problems, or none."""

    def check(self, item: SchemaPlan) -> list[str]: ...


@dataclass
class SchemaPlanReviewerLengthRule:
    max_length: int

    def check(self, item: SchemaPlan) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaPlanThresholdRangeRule:
    min: float
    max: float

    def check(self, item: SchemaPlan) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaPlanSegmentLengthRule:
    max_length: int

    def check(self, item: SchemaPlan) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaPlanLabelLengthRule:
    max_length: int

    def check(self, item: SchemaPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaPlanValidator:
    """Runs every rule of a schema plan."""

    rules: list[SchemaPlanRule]

    def validate(self, item: SchemaPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_plan_validator() -> SchemaPlanValidator:
    return SchemaPlanValidator(
        rules=[SchemaPlanReviewerLengthRule(max_length=16), SchemaPlanThresholdRangeRule(min=4.4, max=3199.1), SchemaPlanSegmentLengthRule(max_length=1000), SchemaPlanLabelLengthRule(max_length=1000)],
    )


class SchemaPlanStore(Protocol):
    """Keeps schema plans by code."""

    def find(self, code: str) -> SchemaPlan | None: ...

    def save(self, item: SchemaPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaPlan]: ...


@dataclass
class MemorySchemaPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaPlan]
    order: list[str]

    def find(self, code: str) -> SchemaPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaPlan) -> None:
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

    def list(self) -> list[SchemaPlan]:
        out: list[SchemaPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_plan_store() -> SchemaPlanStore:
    return MemorySchemaPlanStore(items={}, order=[])


@dataclass
class CachedSchemaPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaPlanStore
    entries: dict[str, SchemaPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaPlan]:
        return self.inner.list()


def new_cached_schema_plan_store(inner: MemorySchemaPlanStore, ttl: int, clock: Clock) -> SchemaPlanStore:
    return CachedSchemaPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaPlanQuery:
    """Selects schema plans. Empty fields match all."""

    segment: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaPlan) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaPlan]) -> list[SchemaPlan]:
        matched: list[SchemaPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_plans(store: SchemaPlanStore, query: SchemaPlanQuery) -> list[SchemaPlan]:
    return query.apply(store.list())


class SchemaPlanFactor(Protocol):
    """One step of the schema plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaPlan, value: float) -> float: ...


@dataclass
class PercentSchemaPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaPlanThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: SchemaPlan, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class RoundingSchemaPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSchemaPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSchemaPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SchemaPlanEngine:
    """Runs the schema plan steps in order and keeps a trace of each."""

    steps: list[SchemaPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SchemaPlan) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schema_plan_engine() -> SchemaPlanEngine:
    return SchemaPlanEngine(
        steps=[PercentSchemaPlanAdjuster(percent=22.2), SchemaPlanThresholdOffsetAdjuster(weight=0.45), RoundingSchemaPlanAdjuster(step=1.0), MinimumSchemaPlanAdjuster(minimum=2.7), TieredSchemaPlanAdjuster(bounds=[988.0, 2272.0], rates=[1.13, 0.98])],
        trace=[],
        floor=2.8,
        ceiling=73076.6,
    )


@dataclass
class SchemaPlanReport:
    """Totals of schema plans by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_schema_plan_report(title: str, items: list[SchemaPlan], clock: Clock) -> SchemaPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return SchemaPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaPlanService:
    """Moves schema plans through their life cycle and keeps a journal of what it did."""

    store: SchemaPlanStore
    validator: SchemaPlanValidator
    clock: Clock
    journal: list[str]
    engine: SchemaPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaPlanStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaPlanStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema plan {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_schema_plan_service(store: SchemaPlanStore, clock: Clock) -> SchemaPlanService:
    return SchemaPlanService(
        store=store,
        validator=default_schema_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_plan_engine(),
    )


def schema_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_schema_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_schema_forecasts_for_plan(items: list[TieredSchemaForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_schema_plans_from_forecast(items: list[TieredSchemaForecast]) -> list[SchemaPlan]:
    out: list[SchemaPlan] = []
    for item in items:
        derived = new_schema_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_schema_plan(item: SchemaPlan) -> float:
    return default_schema_tier_weight(5, True)
