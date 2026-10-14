"""Strict metric milestones: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictMetricMilestoneStatus(StrEnum):
    """Where a strict metric milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictMetricMilestone:
    """The record of a strict metric milestone and its current status."""

    code: str
    name: str
    priority: int
    ratio: float
    partition: str
    country: str
    amount: float
    weight: float
    region: str
    currency: str
    status: StrictMetricMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMetricMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictMetricMilestoneStatus) -> bool:
        match self.status:
            case StrictMetricMilestoneStatus.PROPOSED:
                match next_:
                    case StrictMetricMilestoneStatus.APPROVED | StrictMetricMilestoneStatus.REJECTED:
                        return True
                return False
            case StrictMetricMilestoneStatus.APPROVED:
                match next_:
                    case StrictMetricMilestoneStatus.REJECTED | StrictMetricMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case StrictMetricMilestoneStatus.REJECTED:
                match next_:
                    case StrictMetricMilestoneStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMetricMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict metric milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(self.weight + self.amount, 2)

    def copy(self) -> StrictMetricMilestone:
        return StrictMetricMilestone(
            code=self.code,
            name=self.name,
            priority=self.priority,
            ratio=self.ratio,
            partition=self.partition,
            country=self.country,
            amount=self.amount,
            weight=self.weight,
            region=self.region,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_metric_milestone(code: str, name: str) -> StrictMetricMilestone:
    """Starts a strict metric milestone in status proposed."""
    return StrictMetricMilestone(
        code=code,
        name=name,
        priority=0,
        ratio=0.0,
        partition="",
        country="",
        amount=0.0,
        weight=0.0,
        region="",
        currency="",
        status=StrictMetricMilestoneStatus.PROPOSED,
    )


class StrictMetricMilestoneRule(Protocol):
    """A rule a strict metric milestone must pass. Check returns its problems, or none."""

    def check(self, item: StrictMetricMilestone) -> list[str]: ...


@dataclass
class StrictMetricMilestoneCountryLengthRule:
    max_length: int

    def check(self, item: StrictMetricMilestone) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: StrictMetricMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictMetricMilestoneAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: StrictMetricMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is blocked"]
        return []


@dataclass
class StrictMetricMilestoneValidator:
    """Runs every rule of a strict metric milestone."""

    rules: list[StrictMetricMilestoneRule]

    def validate(self, item: StrictMetricMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictMetricMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMetricMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_metric_milestone_validator() -> StrictMetricMilestoneValidator:
    return StrictMetricMilestoneValidator(
        rules=[StrictMetricMilestoneCountryLengthRule(max_length=86400), StrictMetricMilestoneCodePrefixRule(prefix="REF"), StrictMetricMilestoneAllowedPartitionRule(allowed=["pending", "default", "fallback"])],
    )


class StrictMetricMilestoneStore(Protocol):
    """Keeps strict metric milestones by code."""

    def find(self, code: str) -> StrictMetricMilestone | None: ...

    def save(self, item: StrictMetricMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMetricMilestone]: ...


@dataclass
class MemoryStrictMetricMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMetricMilestone]
    order: list[str]

    def find(self, code: str) -> StrictMetricMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMetricMilestone) -> None:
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

    def list(self) -> list[StrictMetricMilestone]:
        out: list[StrictMetricMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_metric_milestone_store() -> StrictMetricMilestoneStore:
    return MemoryStrictMetricMilestoneStore(items={}, order=[])


@dataclass
class CachedStrictMetricMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMetricMilestoneStore
    entries: dict[str, StrictMetricMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMetricMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMetricMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMetricMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMetricMilestone]:
        return self.inner.list()


def new_cached_strict_metric_milestone_store(
    inner: MemoryStrictMetricMilestoneStore,
    ttl: int,
    clock: Clock,
) -> StrictMetricMilestoneStore:
    return CachedStrictMetricMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMetricMilestoneQuery:
    """Selects strict metric milestones. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMetricMilestone) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMetricMilestone]) -> list[StrictMetricMilestone]:
        matched: list[StrictMetricMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_metric_milestones(
    store: StrictMetricMilestoneStore,
    query: StrictMetricMilestoneQuery,
) -> list[StrictMetricMilestone]:
    return query.apply(store.list())


class StrictMetricMilestoneAdjuster(Protocol):
    """One step of the strict metric milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMetricMilestone, value: float) -> float: ...


@dataclass
class TieredStrictMetricMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictMetricMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictMetricMilestonePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: StrictMetricMilestone, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class FlaggedStrictMetricMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictMetricMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStrictMetricMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictMetricMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictMetricMilestoneEngine:
    """Runs the strict metric milestone steps in order and keeps a trace of each."""

    steps: list[StrictMetricMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictMetricMilestone) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictMetricMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_metric_milestone_engine(flags: Registry) -> StrictMetricMilestoneEngine:
    return StrictMetricMilestoneEngine(
        steps=[TieredStrictMetricMilestoneAdjuster(bounds=[4720.0, 8898.0], rates=[1.13, 1.12]), StrictMetricMilestonePriorityOffsetAdjuster(weight=0.7), FlaggedStrictMetricMilestoneAdjuster(flags=flags, flag="strict-metric-milestone-manual", percent=-9.1), PercentStrictMetricMilestoneAdjuster(percent=-22.2)],
        trace=[],
        floor=0.1,
        ceiling=89090.1,
    )


@dataclass
class StrictMetricMilestoneReport:
    """Totals of strict metric milestones by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_strict_metric_milestone_report(
    title: str,
    items: list[StrictMetricMilestone],
    clock: Clock,
) -> StrictMetricMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return StrictMetricMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictMetricMilestoneWorkflow:
    """Moves strict metric milestones through their life cycle and keeps a journal of what it did."""

    store: StrictMetricMilestoneStore
    validator: StrictMetricMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: StrictMetricMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict metric milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictMetricMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict metric milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictMetricMilestoneStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict metric milestone {code} not found")
        result = self.engine.compute(item)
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


def new_strict_metric_milestone_workflow(
    store: StrictMetricMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> StrictMetricMilestoneWorkflow:
    return StrictMetricMilestoneWorkflow(
        store=store,
        validator=default_strict_metric_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_metric_milestone_engine(flags),
    )


def strict_metric_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_strict_metric_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_metric_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
