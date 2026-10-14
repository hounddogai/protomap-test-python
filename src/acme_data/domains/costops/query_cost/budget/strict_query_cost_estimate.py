"""Strict query cost estimates: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.cluster_proposal.idle_cluster_review import idle_cluster_review_bucket
from acme_data.domains.costops.idle_cluster.cluster_proposal.manual_idle_cluster_proposal import (
    ManualIdleClusterProposal,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictQueryCostEstimateStatus(StrEnum):
    """Where a strict query cost estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictQueryCostEstimate:
    """One strict query cost estimate, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    model_id: str
    score: float
    accuracy: float
    starts_at: int
    rate: float
    version: int
    floor_value: float
    summary: str
    status: StrictQueryCostEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQueryCostEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictQueryCostEstimateStatus) -> bool:
        match self.status:
            case StrictQueryCostEstimateStatus.OPEN:
                match next_:
                    case StrictQueryCostEstimateStatus.RESOLVED:
                        return True
                return False
            case StrictQueryCostEstimateStatus.IN_REVIEW:
                match next_:
                    case StrictQueryCostEstimateStatus.ARCHIVED:
                        return True
                return False
            case StrictQueryCostEstimateStatus.RESOLVED:
                return next_ == StrictQueryCostEstimateStatus.ARCHIVED
            case StrictQueryCostEstimateStatus.REOPENED:
                return next_ == StrictQueryCostEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictQueryCostEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict query cost estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(float(self.starts_at) * self.ceiling, 2)

    def copy(self) -> StrictQueryCostEstimate:
        return StrictQueryCostEstimate(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            model_id=self.model_id,
            score=self.score,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            rate=self.rate,
            version=self.version,
            floor_value=self.floor_value,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_query_cost_estimate(code: str, name: str) -> StrictQueryCostEstimate:
    """Starts a strict query cost estimate in status open."""
    return StrictQueryCostEstimate(
        code=code,
        name=name,
        ceiling=0.0,
        model_id="",
        score=0.0,
        accuracy=0.0,
        starts_at=0,
        rate=0.0,
        version=0,
        floor_value=0.0,
        summary="",
        status=StrictQueryCostEstimateStatus.OPEN,
    )


class StrictQueryCostEstimateRule(Protocol):
    """A rule a strict query cost estimate must pass. Check returns its problems, or none."""

    def check(self, item: StrictQueryCostEstimate) -> list[str]: ...


@dataclass
class StrictQueryCostEstimateNameLengthRule:
    max_length: int

    def check(self, item: StrictQueryCostEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryCostEstimateRequiredModelIdRule:
    message: str

    def check(self, item: StrictQueryCostEstimate) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictQueryCostEstimateAllowedNameRule:
    allowed: list[str]

    def check(self, item: StrictQueryCostEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class StrictQueryCostEstimateStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictQueryCostEstimate) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class StrictQueryCostEstimateCodeLengthRule:
    max_length: int

    def check(self, item: StrictQueryCostEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryCostEstimateModelIdLengthRule:
    max_length: int

    def check(self, item: StrictQueryCostEstimate) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryCostEstimateValidator:
    """Runs every rule of a strict query cost estimate."""

    rules: list[StrictQueryCostEstimateRule]

    def validate(self, item: StrictQueryCostEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictQueryCostEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictQueryCostEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_query_cost_estimate_validator() -> StrictQueryCostEstimateValidator:
    return StrictQueryCostEstimateValidator(
        rules=[StrictQueryCostEstimateNameLengthRule(max_length=120), StrictQueryCostEstimateRequiredModelIdRule(message="strict query cost estimate needs an entry"), StrictQueryCostEstimateAllowedNameRule(allowed=["scheduled"]), StrictQueryCostEstimateStartsAtRangeRule(min=80, max=86400), StrictQueryCostEstimateCodeLengthRule(max_length=1000), StrictQueryCostEstimateModelIdLengthRule(max_length=16)],
    )


class StrictQueryCostEstimateStore(Protocol):
    """Keeps strict query cost estimates by code."""

    def find(self, code: str) -> StrictQueryCostEstimate | None: ...

    def save(self, item: StrictQueryCostEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictQueryCostEstimate]: ...


@dataclass
class MemoryStrictQueryCostEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictQueryCostEstimate]
    order: list[str]

    def find(self, code: str) -> StrictQueryCostEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictQueryCostEstimate) -> None:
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

    def list(self) -> list[StrictQueryCostEstimate]:
        out: list[StrictQueryCostEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_query_cost_estimate_store() -> StrictQueryCostEstimateStore:
    return MemoryStrictQueryCostEstimateStore(items={}, order=[])


@dataclass
class CachedStrictQueryCostEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictQueryCostEstimateStore
    entries: dict[str, StrictQueryCostEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictQueryCostEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictQueryCostEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictQueryCostEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictQueryCostEstimate]:
        return self.inner.list()


def new_cached_strict_query_cost_estimate_store(
    inner: MemoryStrictQueryCostEstimateStore,
    ttl: int,
    clock: Clock,
) -> StrictQueryCostEstimateStore:
    return CachedStrictQueryCostEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictQueryCostEstimateQuery:
    """Selects strict query cost estimates. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictQueryCostEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictQueryCostEstimate]) -> list[StrictQueryCostEstimate]:
        matched: list[StrictQueryCostEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_query_cost_estimates(
    store: StrictQueryCostEstimateStore,
    query: StrictQueryCostEstimateQuery,
) -> list[StrictQueryCostEstimate]:
    return query.apply(store.list())


class StrictQueryCostEstimateModifier(Protocol):
    """One step of the strict query cost estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictQueryCostEstimate, value: float) -> float: ...


@dataclass
class FlaggedStrictQueryCostEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictQueryCostEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictQueryCostEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictQueryCostEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStrictQueryCostEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictQueryCostEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictQueryCostEstimateEngine:
    """Runs the strict query cost estimate steps in order and keeps a trace of each."""

    steps: list[StrictQueryCostEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictQueryCostEstimate) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[StrictQueryCostEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_query_cost_estimate_engine(flags: Registry) -> StrictQueryCostEstimateEngine:
    return StrictQueryCostEstimateEngine(
        steps=[FlaggedStrictQueryCostEstimateAdjuster(flags=flags, flag="strict-query-cost-estimate-adaptive", percent=9.9), CapStrictQueryCostEstimateAdjuster(cap=8023.0), TieredStrictQueryCostEstimateAdjuster(bounds=[4290.0, 7038.0, 7580.0], rates=[0.93, 0.94, 0.88])],
        trace=[],
        floor=0.6,
        ceiling=89547.6,
    )


@dataclass
class StrictQueryCostEstimateReport:
    """Totals of strict query cost estimates by name."""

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


def build_strict_query_cost_estimate_report(
    title: str,
    items: list[StrictQueryCostEstimate],
    clock: Clock,
) -> StrictQueryCostEstimateReport:
    groups: dict[str, list[StrictQueryCostEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictQueryCostEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return StrictQueryCostEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictQueryCostEstimateManager:
    """Moves strict query cost estimates through their life cycle and keeps a journal of what it did."""

    store: StrictQueryCostEstimateStore
    validator: StrictQueryCostEstimateValidator
    clock: Clock
    journal: list[str]
    engine: StrictQueryCostEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict query cost estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictQueryCostEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict query cost estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictQueryCostEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict query cost estimate {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_strict_query_cost_estimate_manager(
    store: StrictQueryCostEstimateStore,
    clock: Clock,
    flags: Registry,
) -> StrictQueryCostEstimateManager:
    return StrictQueryCostEstimateManager(
        store=store,
        validator=default_strict_query_cost_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_query_cost_estimate_engine(flags),
    )


def strict_query_cost_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_query_cost_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_query_cost_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37375.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37375.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_manual_idle_cluster_proposals_for_estimate(
    items: list[ManualIdleClusterProposal],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_strict_query_cost_estimates_from_proposal(
    items: list[ManualIdleClusterProposal],
) -> list[StrictQueryCostEstimate]:
    out: list[StrictQueryCostEstimate] = []
    for item in items:
        derived = new_strict_query_cost_estimate(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_strict_query_cost_estimate(item: StrictQueryCostEstimate) -> str:
    return idle_cluster_review_bucket(item.adjusted_total())
