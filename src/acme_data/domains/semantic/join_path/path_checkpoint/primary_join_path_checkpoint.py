"""Primary join path checkpoints: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.rule.adaptive_view_budget import normalize_adaptive_view_budget_code
from acme_data.domains.semantic.view.rule.legacy_view_rule import LegacyViewRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryJoinPathCheckpointStatus(StrEnum):
    """Where a primary join path checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryJoinPathCheckpoint:
    """A primary join path checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    amount: float
    unit: str
    summary: str
    updated_at: int
    description: str
    floor_value: float
    status: PrimaryJoinPathCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryJoinPathCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryJoinPathCheckpointStatus) -> bool:
        match self.status:
            case PrimaryJoinPathCheckpointStatus.PLANNED:
                return next_ == PrimaryJoinPathCheckpointStatus.SCHEDULED or next_ == PrimaryJoinPathCheckpointStatus.CANCELLED
            case PrimaryJoinPathCheckpointStatus.SCHEDULED:
                return next_ == PrimaryJoinPathCheckpointStatus.CANCELLED
            case PrimaryJoinPathCheckpointStatus.IN_PROGRESS:
                match next_:
                    case PrimaryJoinPathCheckpointStatus.CANCELLED:
                        return True
                return False
            case PrimaryJoinPathCheckpointStatus.COMPLETED:
                match next_:
                    case PrimaryJoinPathCheckpointStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryJoinPathCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary join path checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(float(self.updated_at) - self.floor_value, 2)

    def copy(self) -> PrimaryJoinPathCheckpoint:
        return PrimaryJoinPathCheckpoint(
            code=self.code,
            label=self.label,
            amount=self.amount,
            unit=self.unit,
            summary=self.summary,
            updated_at=self.updated_at,
            description=self.description,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_join_path_checkpoint(code: str, label: str) -> PrimaryJoinPathCheckpoint:
    """Starts a primary join path checkpoint in status planned."""
    return PrimaryJoinPathCheckpoint(
        code=code,
        label=label,
        amount=0.0,
        unit="",
        summary="",
        updated_at=0,
        description="",
        floor_value=0.0,
        status=PrimaryJoinPathCheckpointStatus.PLANNED,
    )


class PrimaryJoinPathCheckpointRule(Protocol):
    """A rule a primary join path checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryJoinPathCheckpoint) -> list[str]: ...


@dataclass
class PrimaryJoinPathCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryJoinPathCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryJoinPathCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryJoinPathCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryJoinPathCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryJoinPathCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryJoinPathCheckpointAmountRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryJoinPathCheckpoint) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryJoinPathCheckpointValidator:
    """Runs every rule of a primary join path checkpoint."""

    rules: list[PrimaryJoinPathCheckpointRule]

    def validate(self, item: PrimaryJoinPathCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryJoinPathCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryJoinPathCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_join_path_checkpoint_validator() -> PrimaryJoinPathCheckpointValidator:
    return PrimaryJoinPathCheckpointValidator(
        rules=[PrimaryJoinPathCheckpointCodeLengthRule(max_length=1000), PrimaryJoinPathCheckpointCodePrefixRule(prefix="REF"), PrimaryJoinPathCheckpointLabelLengthRule(max_length=1000), PrimaryJoinPathCheckpointAmountRangeRule(min=9.2, max=3698.0)],
    )


class PrimaryJoinPathCheckpointStore(Protocol):
    """Keeps primary join path checkpoints by code."""

    def find(self, code: str) -> PrimaryJoinPathCheckpoint | None: ...

    def save(self, item: PrimaryJoinPathCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryJoinPathCheckpoint]: ...


@dataclass
class MemoryPrimaryJoinPathCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryJoinPathCheckpoint]
    order: list[str]

    def find(self, code: str) -> PrimaryJoinPathCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryJoinPathCheckpoint) -> None:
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

    def list(self) -> list[PrimaryJoinPathCheckpoint]:
        out: list[PrimaryJoinPathCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_join_path_checkpoint_store() -> PrimaryJoinPathCheckpointStore:
    return MemoryPrimaryJoinPathCheckpointStore(items={}, order=[])


@dataclass
class CachedPrimaryJoinPathCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryJoinPathCheckpointStore
    entries: dict[str, PrimaryJoinPathCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryJoinPathCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryJoinPathCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryJoinPathCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryJoinPathCheckpoint]:
        return self.inner.list()


def new_cached_primary_join_path_checkpoint_store(
    inner: MemoryPrimaryJoinPathCheckpointStore,
    ttl: int,
    clock: Clock,
) -> PrimaryJoinPathCheckpointStore:
    return CachedPrimaryJoinPathCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryJoinPathCheckpointQuery:
    """Selects primary join path checkpoints. Empty fields match all."""

    unit: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryJoinPathCheckpoint) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryJoinPathCheckpoint]) -> list[PrimaryJoinPathCheckpoint]:
        matched: list[PrimaryJoinPathCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_join_path_checkpoints(
    store: PrimaryJoinPathCheckpointStore,
    query: PrimaryJoinPathCheckpointQuery,
) -> list[PrimaryJoinPathCheckpoint]:
    return query.apply(store.list())


class PrimaryJoinPathCheckpointStep(Protocol):
    """One step of the primary join path checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryJoinPathCheckpoint, value: float) -> float: ...


@dataclass
class PrimaryJoinPathCheckpointAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: PrimaryJoinPathCheckpoint, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class MinimumPrimaryJoinPathCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryJoinPathCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryJoinPathCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryJoinPathCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitPrimaryJoinPathCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PrimaryJoinPathCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPrimaryJoinPathCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryJoinPathCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryJoinPathCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryJoinPathCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryJoinPathCheckpointEngine:
    """Runs the primary join path checkpoint steps in order and keeps a trace of each."""

    steps: list[PrimaryJoinPathCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryJoinPathCheckpoint) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryJoinPathCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_join_path_checkpoint_engine() -> PrimaryJoinPathCheckpointEngine:
    return PrimaryJoinPathCheckpointEngine(
        steps=[PrimaryJoinPathCheckpointAmountOffsetAdjuster(weight=1.51), MinimumPrimaryJoinPathCheckpointAdjuster(minimum=10.7), PercentPrimaryJoinPathCheckpointAdjuster(percent=19.0), UnitPrimaryJoinPathCheckpointAdjuster(factors={"central": 0.75, "online": 0.94}), RoundingPrimaryJoinPathCheckpointAdjuster(step=0.25), TieredPrimaryJoinPathCheckpointAdjuster(bounds=[3765.0, 6856.0], rates=[1.09, 0.81])],
        trace=[],
        floor=3.0,
        ceiling=53384.3,
    )


@dataclass
class PrimaryJoinPathCheckpointReport:
    """Totals of primary join path checkpoints by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_primary_join_path_checkpoint_report(
    title: str,
    items: list[PrimaryJoinPathCheckpoint],
    clock: Clock,
) -> PrimaryJoinPathCheckpointReport:
    groups: dict[str, list[PrimaryJoinPathCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryJoinPathCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PrimaryJoinPathCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_join_path_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_join_path_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28752.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28752.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_primary_join_path_checkpoint(score: float) -> str:
    """Names the band a primary join path checkpoint score falls in."""
    if score < 6.1:
        return "high"
    if score < 13.0:
        return "elevated"
    if score < 57.5:
        return "ok"
    return "watch"


def summarize_legacy_view_rules_for_checkpoint(items: list[LegacyViewRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_primary_join_path_checkpoints_from_rule(items: list[LegacyViewRule]) -> list[PrimaryJoinPathCheckpoint]:
    out: list[PrimaryJoinPathCheckpoint] = []
    for item in items:
        derived = new_primary_join_path_checkpoint(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_primary_join_path_checkpoint(item: PrimaryJoinPathCheckpoint) -> str:
    return normalize_adaptive_view_budget_code(item.code)
