"""Seasonal throttle adjustments: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.proposal.cursor_proposal import CursorProposal, cursor_proposal_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalThrottleAdjustmentStatus(StrEnum):
    """Where a seasonal throttle adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalThrottleAdjustment:
    """One seasonal throttle adjustment, with what the planners need to act on it."""

    code: str
    label: str
    batch_size: int
    minimum: float
    cost: float
    created_at: int
    floor_value: float
    threshold: float
    ends_at: int
    notes: str
    status: SeasonalThrottleAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalThrottleAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalThrottleAdjustmentStatus) -> bool:
        match self.status:
            case SeasonalThrottleAdjustmentStatus.PROPOSED:
                return next_ == SeasonalThrottleAdjustmentStatus.REJECTED or next_ == SeasonalThrottleAdjustmentStatus.WITHDRAWN
            case SeasonalThrottleAdjustmentStatus.APPROVED:
                match next_:
                    case SeasonalThrottleAdjustmentStatus.REJECTED:
                        return True
                return False
            case SeasonalThrottleAdjustmentStatus.REJECTED:
                match next_:
                    case SeasonalThrottleAdjustmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalThrottleAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal throttle adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal throttle adjustment'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) + self.floor_value, 2)

    def copy(self) -> SeasonalThrottleAdjustment:
        return SeasonalThrottleAdjustment(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            minimum=self.minimum,
            cost=self.cost,
            created_at=self.created_at,
            floor_value=self.floor_value,
            threshold=self.threshold,
            ends_at=self.ends_at,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_throttle_adjustment(code: str, label: str) -> SeasonalThrottleAdjustment:
    """Starts a seasonal throttle adjustment in status proposed."""
    return SeasonalThrottleAdjustment(
        code=code,
        label=label,
        batch_size=0,
        minimum=0.0,
        cost=0.0,
        created_at=0,
        floor_value=0.0,
        threshold=0.0,
        ends_at=0,
        notes="",
        status=SeasonalThrottleAdjustmentStatus.PROPOSED,
    )


class SeasonalThrottleAdjustmentRule(Protocol):
    """A rule a seasonal throttle adjustment must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalThrottleAdjustment) -> list[str]: ...


@dataclass
class SeasonalThrottleAdjustmentNotesLengthRule:
    max_length: int

    def check(self, item: SeasonalThrottleAdjustment) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalThrottleAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalThrottleAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalThrottleAdjustmentCostRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalThrottleAdjustment) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalThrottleAdjustmentRequiredLabelRule:
    message: str

    def check(self, item: SeasonalThrottleAdjustment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalThrottleAdjustmentValidator:
    """Runs every rule of a seasonal throttle adjustment."""

    rules: list[SeasonalThrottleAdjustmentRule]

    def validate(self, item: SeasonalThrottleAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalThrottleAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalThrottleAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_throttle_adjustment_validator() -> SeasonalThrottleAdjustmentValidator:
    return SeasonalThrottleAdjustmentValidator(
        rules=[SeasonalThrottleAdjustmentNotesLengthRule(max_length=3600), SeasonalThrottleAdjustmentCodeLengthRule(max_length=255), SeasonalThrottleAdjustmentCostRangeRule(min=2.7, max=4689.0), SeasonalThrottleAdjustmentRequiredLabelRule(message="seasonal throttle adjustment needs this field")],
    )


class SeasonalThrottleAdjustmentStore(Protocol):
    """Keeps seasonal throttle adjustments by code."""

    def find(self, code: str) -> SeasonalThrottleAdjustment | None: ...

    def save(self, item: SeasonalThrottleAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalThrottleAdjustment]: ...


@dataclass
class MemorySeasonalThrottleAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalThrottleAdjustment]
    order: list[str]

    def find(self, code: str) -> SeasonalThrottleAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalThrottleAdjustment) -> None:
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

    def list(self) -> list[SeasonalThrottleAdjustment]:
        out: list[SeasonalThrottleAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_throttle_adjustment_store() -> SeasonalThrottleAdjustmentStore:
    return MemorySeasonalThrottleAdjustmentStore(items={}, order=[])


@dataclass
class CachedSeasonalThrottleAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalThrottleAdjustmentStore
    entries: dict[str, SeasonalThrottleAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalThrottleAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalThrottleAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalThrottleAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalThrottleAdjustment]:
        return self.inner.list()


def new_cached_seasonal_throttle_adjustment_store(
    inner: MemorySeasonalThrottleAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> SeasonalThrottleAdjustmentStore:
    return CachedSeasonalThrottleAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalThrottleAdjustmentQuery:
    """Selects seasonal throttle adjustments. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalThrottleAdjustment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalThrottleAdjustment]) -> list[SeasonalThrottleAdjustment]:
        matched: list[SeasonalThrottleAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_throttle_adjustments(
    store: SeasonalThrottleAdjustmentStore,
    query: SeasonalThrottleAdjustmentQuery,
) -> list[SeasonalThrottleAdjustment]:
    return query.apply(store.list())


class SeasonalThrottleAdjustmentFactor(Protocol):
    """One step of the seasonal throttle adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalThrottleAdjustment, value: float) -> float: ...


@dataclass
class RoundingSeasonalThrottleAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalThrottleAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalThrottleAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalThrottleAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSeasonalThrottleAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalThrottleAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalThrottleAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalThrottleAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalThrottleAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalThrottleAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalThrottleAdjustmentEngine:
    """Runs the seasonal throttle adjustment steps in order and keeps a trace of each."""

    steps: list[SeasonalThrottleAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalThrottleAdjustment) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalThrottleAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_throttle_adjustment_engine(flags: Registry) -> SeasonalThrottleAdjustmentEngine:
    return SeasonalThrottleAdjustmentEngine(
        steps=[RoundingSeasonalThrottleAdjustmentAdjuster(step=0.5), PercentSeasonalThrottleAdjustmentAdjuster(percent=-24.9), FlaggedSeasonalThrottleAdjustmentAdjuster(flags=flags, flag="seasonal-throttle-adjustment-tiered", percent=3.3), CapSeasonalThrottleAdjustmentAdjuster(cap=6898.0), TieredSeasonalThrottleAdjustmentAdjuster(bounds=[901.0, 5866.0, 6268.0], rates=[0.87, 0.86, 1.14])],
        trace=[],
        floor=2.4,
        ceiling=92867.4,
    )


@dataclass
class SeasonalThrottleAdjustmentReport:
    """Totals of seasonal throttle adjustments by label."""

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


def build_seasonal_throttle_adjustment_report(
    title: str,
    items: list[SeasonalThrottleAdjustment],
    clock: Clock,
) -> SeasonalThrottleAdjustmentReport:
    groups: dict[str, list[SeasonalThrottleAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalThrottleAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return SeasonalThrottleAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_seasonal_throttle_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-throttle-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_seasonal_throttle_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cursor_proposals_for_adjustment(items: list[CursorProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_seasonal_throttle_adjustments_from_proposal(
    items: list[CursorProposal],
) -> list[SeasonalThrottleAdjustment]:
    out: list[SeasonalThrottleAdjustment] = []
    for item in items:
        derived = new_seasonal_throttle_adjustment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_seasonal_throttle_adjustment(item: SeasonalThrottleAdjustment) -> str:
    return cursor_proposal_bucket(item.weighted_volume())
