"""Throttle proposals: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottleProposalStatus(StrEnum):
    """Where a throttle proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ThrottleProposal:
    """The record of a throttle proposal and its current status."""

    code: str
    label: str
    partition: str
    priority: int
    updated_at: int
    region: str
    status: ThrottleProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ThrottleProposalStatus) -> bool:
        match self.status:
            case ThrottleProposalStatus.PLANNED:
                return next_ == ThrottleProposalStatus.COMPLETED or next_ == ThrottleProposalStatus.CANCELLED
            case ThrottleProposalStatus.SCHEDULED:
                return next_ == ThrottleProposalStatus.IN_PROGRESS or next_ == ThrottleProposalStatus.CANCELLED
            case ThrottleProposalStatus.IN_PROGRESS:
                match next_:
                    case ThrottleProposalStatus.CANCELLED:
                        return True
                return False
            case ThrottleProposalStatus.COMPLETED:
                match next_:
                    case ThrottleProposalStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.priority) * float(self.updated_at), 2)

    def copy(self) -> ThrottleProposal:
        return ThrottleProposal(
            code=self.code,
            label=self.label,
            partition=self.partition,
            priority=self.priority,
            updated_at=self.updated_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_throttle_proposal(code: str, label: str) -> ThrottleProposal:
    """Starts a throttle proposal in status planned."""
    return ThrottleProposal(
        code=code,
        label=label,
        partition="",
        priority=0,
        updated_at=0,
        region="",
        status=ThrottleProposalStatus.PLANNED,
    )


class ThrottleProposalRule(Protocol):
    """A rule a throttle proposal must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleProposal) -> list[str]: ...


@dataclass
class ThrottleProposalRequiredRegionRule:
    message: str

    def check(self, item: ThrottleProposal) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleProposalLabelLengthRule:
    max_length: int

    def check(self, item: ThrottleProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleProposalUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleProposal) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ThrottleProposalValidator:
    """Runs every rule of a throttle proposal."""

    rules: list[ThrottleProposalRule]

    def validate(self, item: ThrottleProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_proposal_validator() -> ThrottleProposalValidator:
    return ThrottleProposalValidator(
        rules=[ThrottleProposalRequiredRegionRule(message="throttle proposal needs an entry"), ThrottleProposalLabelLengthRule(max_length=1000), ThrottleProposalUpdatedAtRangeRule(min=16, max=255)],
    )


class ThrottleProposalStore(Protocol):
    """Keeps throttle proposals by code."""

    def find(self, code: str) -> ThrottleProposal | None: ...

    def save(self, item: ThrottleProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleProposal]: ...


@dataclass
class MemoryThrottleProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleProposal]
    order: list[str]

    def find(self, code: str) -> ThrottleProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleProposal) -> None:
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

    def list(self) -> list[ThrottleProposal]:
        out: list[ThrottleProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_proposal_store() -> ThrottleProposalStore:
    return MemoryThrottleProposalStore(items={}, order=[])


@dataclass
class CachedThrottleProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleProposalStore
    entries: dict[str, ThrottleProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleProposal]:
        return self.inner.list()


def new_cached_throttle_proposal_store(
    inner: MemoryThrottleProposalStore,
    ttl: int,
    clock: Clock,
) -> ThrottleProposalStore:
    return CachedThrottleProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleProposalQuery:
    """Selects throttle proposals. Empty fields match all."""

    region: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleProposal) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleProposal]) -> list[ThrottleProposal]:
        matched: list[ThrottleProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_proposals(store: ThrottleProposalStore, query: ThrottleProposalQuery) -> list[ThrottleProposal]:
    return query.apply(store.list())


class ThrottleProposalStep(Protocol):
    """One step of the throttle proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleProposal, value: float) -> float: ...


@dataclass
class RoundingThrottleProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionThrottleProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ThrottleProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredThrottleProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumThrottleProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapThrottleProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ThrottleProposalEngine:
    """Runs the throttle proposal steps in order and keeps a trace of each."""

    steps: list[ThrottleProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ThrottleProposal) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_throttle_proposal_engine() -> ThrottleProposalEngine:
    return ThrottleProposalEngine(
        steps=[RoundingThrottleProposalAdjuster(step=1.0), RegionThrottleProposalAdjuster(factors={"retail": 0.94, "west": 0.73}), TieredThrottleProposalAdjuster(bounds=[1343.0, 1709.0, 4332.0, 4622.0], rates=[1.13, 0.96, 1.08, 1.09]), MinimumThrottleProposalAdjuster(minimum=16.7), CapThrottleProposalAdjuster(cap=2113.0)],
        trace=[],
        floor=1.6,
        ceiling=68147.0,
    )


@dataclass
class ThrottleProposalReport:
    """Totals of throttle proposals by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_throttle_proposal_report(
    title: str,
    items: list[ThrottleProposal],
    clock: Clock,
) -> ThrottleProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ThrottleProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def throttle_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_throttle_proposal(score: float) -> str:
    """Names the band a throttle proposal score falls in."""
    if score < 42.4:
        return "low"
    if score < 80.4:
        return "minimal"
    return "medium"


def normalize_throttle_proposal_code(code: str) -> str:
    """Puts a throttle proposal code in its canonical TP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TP-"):
        return clean
    return f"TP-{clean.replace(' ', '-')}"
