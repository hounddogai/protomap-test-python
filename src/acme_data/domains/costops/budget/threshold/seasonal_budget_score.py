"""Seasonal budget scores: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.cost_estimate.seasonal_query_cost_estimate import (
    SeasonalQueryCostEstimate,
    classify_seasonal_query_cost_estimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalBudgetScoreStatus(StrEnum):
    """Where a seasonal budget score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalBudgetScore:
    """A seasonal budget score. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    description: str
    weight: float
    label: str
    segment: str
    margin: float
    status: SeasonalBudgetScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalBudgetScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalBudgetScoreStatus) -> bool:
        match self.status:
            case SeasonalBudgetScoreStatus.IDLE:
                match next_:
                    case SeasonalBudgetScoreStatus.READY:
                        return True
                return False
            case SeasonalBudgetScoreStatus.WARMING:
                return next_ == SeasonalBudgetScoreStatus.READY or next_ == SeasonalBudgetScoreStatus.STOPPED
            case SeasonalBudgetScoreStatus.READY:
                match next_:
                    case SeasonalBudgetScoreStatus.DRAINING | SeasonalBudgetScoreStatus.STOPPED:
                        return True
                return False
            case SeasonalBudgetScoreStatus.DRAINING:
                return next_ == SeasonalBudgetScoreStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalBudgetScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal budget score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal budget score'} {self.code}"

    def net_total(self) -> float:
        return round(self.weight - self.margin, 2)

    def copy(self) -> SeasonalBudgetScore:
        return SeasonalBudgetScore(
            code=self.code,
            name=self.name,
            partition=self.partition,
            description=self.description,
            weight=self.weight,
            label=self.label,
            segment=self.segment,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_budget_score(code: str, name: str) -> SeasonalBudgetScore:
    """Starts a seasonal budget score in status idle."""
    return SeasonalBudgetScore(
        code=code,
        name=name,
        partition="",
        description="",
        weight=0.0,
        label="",
        segment="",
        margin=0.0,
        status=SeasonalBudgetScoreStatus.IDLE,
    )


class SeasonalBudgetScoreRule(Protocol):
    """A rule a seasonal budget score must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalBudgetScore) -> list[str]: ...


@dataclass
class SeasonalBudgetScoreMarginRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalBudgetScore) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalBudgetScoreRequiredDescriptionRule:
    message: str

    def check(self, item: SeasonalBudgetScore) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBudgetScoreCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalBudgetScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalBudgetScoreValidator:
    """Runs every rule of a seasonal budget score."""

    rules: list[SeasonalBudgetScoreRule]

    def validate(self, item: SeasonalBudgetScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalBudgetScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalBudgetScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_budget_score_validator() -> SeasonalBudgetScoreValidator:
    return SeasonalBudgetScoreValidator(
        rules=[SeasonalBudgetScoreMarginRangeRule(min=3.8, max=2533.6), SeasonalBudgetScoreRequiredDescriptionRule(message="seasonal budget score needs this field"), SeasonalBudgetScoreCodePrefixRule(prefix="X")],
    )


class SeasonalBudgetScoreStore(Protocol):
    """Keeps seasonal budget scores by code."""

    def find(self, code: str) -> SeasonalBudgetScore | None: ...

    def save(self, item: SeasonalBudgetScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalBudgetScore]: ...


@dataclass
class MemorySeasonalBudgetScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalBudgetScore]
    order: list[str]

    def find(self, code: str) -> SeasonalBudgetScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalBudgetScore) -> None:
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

    def list(self) -> list[SeasonalBudgetScore]:
        out: list[SeasonalBudgetScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_budget_score_store() -> SeasonalBudgetScoreStore:
    return MemorySeasonalBudgetScoreStore(items={}, order=[])


@dataclass
class CachedSeasonalBudgetScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalBudgetScoreStore
    entries: dict[str, SeasonalBudgetScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalBudgetScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalBudgetScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalBudgetScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalBudgetScore]:
        return self.inner.list()


def new_cached_seasonal_budget_score_store(
    inner: MemorySeasonalBudgetScoreStore,
    ttl: int,
    clock: Clock,
) -> SeasonalBudgetScoreStore:
    return CachedSeasonalBudgetScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalBudgetScoreQuery:
    """Selects seasonal budget scores. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalBudgetScore) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalBudgetScore]) -> list[SeasonalBudgetScore]:
        matched: list[SeasonalBudgetScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_budget_scores(
    store: SeasonalBudgetScoreStore,
    query: SeasonalBudgetScoreQuery,
) -> list[SeasonalBudgetScore]:
    return query.apply(store.list())


class SeasonalBudgetScoreAdjuster(Protocol):
    """One step of the seasonal budget score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalBudgetScore, value: float) -> float: ...


@dataclass
class RoundingSeasonalBudgetScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalBudgetScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalBudgetScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalBudgetScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalBudgetScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalBudgetScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentSeasonalBudgetScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SeasonalBudgetScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalBudgetScoreEngine:
    """Runs the seasonal budget score steps in order and keeps a trace of each."""

    steps: list[SeasonalBudgetScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalBudgetScore) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalBudgetScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_budget_score_engine() -> SeasonalBudgetScoreEngine:
    return SeasonalBudgetScoreEngine(
        steps=[RoundingSeasonalBudgetScoreAdjuster(step=1.0), CapSeasonalBudgetScoreAdjuster(cap=43720.0), PercentSeasonalBudgetScoreAdjuster(percent=-11.0), SegmentSeasonalBudgetScoreAdjuster(factors={"retail": 1.2, "east": 0.9})],
        trace=[],
        floor=0.3,
        ceiling=61890.8,
    )


@dataclass
class SeasonalBudgetScoreReport:
    """Totals of seasonal budget scores by segment."""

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


def build_seasonal_budget_score_report(
    title: str,
    items: list[SeasonalBudgetScore],
    clock: Clock,
) -> SeasonalBudgetScoreReport:
    groups: dict[str, list[SeasonalBudgetScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalBudgetScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return SeasonalBudgetScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalBudgetScoreCoordinator:
    """Moves seasonal budget scores through their life cycle and keeps a journal of what it did."""

    store: SeasonalBudgetScoreStore
    validator: SeasonalBudgetScoreValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalBudgetScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal budget score {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalBudgetScoreStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal budget score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalBudgetScoreStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal budget score {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_seasonal_budget_score_coordinator(
    store: SeasonalBudgetScoreStore,
    clock: Clock,
) -> SeasonalBudgetScoreCoordinator:
    return SeasonalBudgetScoreCoordinator(
        store=store,
        validator=default_seasonal_budget_score_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_budget_score_engine(),
    )


def merge_seasonal_budget_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_seasonal_budget_score(score: float) -> str:
    """Names the band a seasonal budget score score falls in."""
    if score < 9.1:
        return "high"
    if score < 14.4:
        return "medium"
    if score < 17.0:
        return "critical"
    if score < 41.5:
        return "ok"
    return "minimal"


def seasonal_budget_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def seasonal_budget_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9350.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9350.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_query_cost_estimates_for_score(items: list[SeasonalQueryCostEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_budget_scores_from_estimate(
    items: list[SeasonalQueryCostEstimate],
) -> list[SeasonalBudgetScore]:
    out: list[SeasonalBudgetScore] = []
    for item in items:
        derived = new_seasonal_budget_score(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def score_seasonal_budget_score(item: SeasonalBudgetScore) -> str:
    return classify_seasonal_query_cost_estimate(item.net_total())
