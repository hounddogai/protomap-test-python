"""Primary experiment cycles: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.guardrail_group.default_guardrail_group import (
    DefaultGuardrailGroup,
)
from acme_data.domains.experimentation.guardrail.guardrail_group.legacy_guardrail_checkpoint import (
    classify_legacy_guardrail_checkpoint,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryExperimentCycleStatus(StrEnum):
    """Where a primary experiment cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryExperimentCycle:
    """A primary experiment cycle as the experiment team keeps it."""

    code: str
    name: str
    budget: float
    ends_at: int
    reviewer: str
    freshness_hours: int
    checksum: str
    retries: int
    margin: float
    discount: float
    status: PrimaryExperimentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExperimentCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryExperimentCycleStatus) -> bool:
        match self.status:
            case PrimaryExperimentCycleStatus.PROPOSED:
                return next_ == PrimaryExperimentCycleStatus.APPROVED or next_ == PrimaryExperimentCycleStatus.WITHDRAWN
            case PrimaryExperimentCycleStatus.APPROVED:
                return next_ == PrimaryExperimentCycleStatus.REJECTED or next_ == PrimaryExperimentCycleStatus.WITHDRAWN
            case PrimaryExperimentCycleStatus.REJECTED:
                return next_ == PrimaryExperimentCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryExperimentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary experiment cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(self.budget * self.margin, 2)

    def copy(self) -> PrimaryExperimentCycle:
        return PrimaryExperimentCycle(
            code=self.code,
            name=self.name,
            budget=self.budget,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            freshness_hours=self.freshness_hours,
            checksum=self.checksum,
            retries=self.retries,
            margin=self.margin,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_experiment_cycle(code: str, name: str) -> PrimaryExperimentCycle:
    """Starts a primary experiment cycle in status proposed."""
    return PrimaryExperimentCycle(
        code=code,
        name=name,
        budget=0.0,
        ends_at=0,
        reviewer="",
        freshness_hours=0,
        checksum="",
        retries=0,
        margin=0.0,
        discount=0.0,
        status=PrimaryExperimentCycleStatus.PROPOSED,
    )


class PrimaryExperimentCycleRule(Protocol):
    """A rule a primary experiment cycle must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExperimentCycle) -> list[str]: ...


@dataclass
class PrimaryExperimentCycleRequiredReviewerRule:
    message: str

    def check(self, item: PrimaryExperimentCycle) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExperimentCycleCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryExperimentCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExperimentCycleChecksumLengthRule:
    max_length: int

    def check(self, item: PrimaryExperimentCycle) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExperimentCycleValidator:
    """Runs every rule of a primary experiment cycle."""

    rules: list[PrimaryExperimentCycleRule]

    def validate(self, item: PrimaryExperimentCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryExperimentCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExperimentCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_experiment_cycle_validator() -> PrimaryExperimentCycleValidator:
    return PrimaryExperimentCycleValidator(
        rules=[PrimaryExperimentCycleRequiredReviewerRule(message="primary experiment cycle needs an entry"), PrimaryExperimentCycleCodeLengthRule(max_length=64), PrimaryExperimentCycleChecksumLengthRule(max_length=16)],
    )


class PrimaryExperimentCycleStore(Protocol):
    """Keeps primary experiment cycles by code."""

    def find(self, code: str) -> PrimaryExperimentCycle | None: ...

    def save(self, item: PrimaryExperimentCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExperimentCycle]: ...


@dataclass
class MemoryPrimaryExperimentCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExperimentCycle]
    order: list[str]

    def find(self, code: str) -> PrimaryExperimentCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExperimentCycle) -> None:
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

    def list(self) -> list[PrimaryExperimentCycle]:
        out: list[PrimaryExperimentCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_experiment_cycle_store() -> PrimaryExperimentCycleStore:
    return MemoryPrimaryExperimentCycleStore(items={}, order=[])


@dataclass
class CachedPrimaryExperimentCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExperimentCycleStore
    entries: dict[str, PrimaryExperimentCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExperimentCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExperimentCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExperimentCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExperimentCycle]:
        return self.inner.list()


def new_cached_primary_experiment_cycle_store(
    inner: MemoryPrimaryExperimentCycleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExperimentCycleStore:
    return CachedPrimaryExperimentCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExperimentCycleQuery:
    """Selects primary experiment cycles. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExperimentCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExperimentCycle]) -> list[PrimaryExperimentCycle]:
        matched: list[PrimaryExperimentCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_experiment_cycles(
    store: PrimaryExperimentCycleStore,
    query: PrimaryExperimentCycleQuery,
) -> list[PrimaryExperimentCycle]:
    return query.apply(store.list())


class PrimaryExperimentCycleFactor(Protocol):
    """One step of the primary experiment cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryExperimentCycle, value: float) -> float: ...


@dataclass
class CapPrimaryExperimentCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryExperimentCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryExperimentCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryExperimentCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryExperimentCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryExperimentCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NamePrimaryExperimentCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryExperimentCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryExperimentCycleFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: PrimaryExperimentCycle, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PrimaryExperimentCycleEngine:
    """Runs the primary experiment cycle steps in order and keeps a trace of each."""

    steps: list[PrimaryExperimentCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryExperimentCycle) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryExperimentCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_experiment_cycle_engine() -> PrimaryExperimentCycleEngine:
    return PrimaryExperimentCycleEngine(
        steps=[CapPrimaryExperimentCycleAdjuster(cap=33263.0), MinimumPrimaryExperimentCycleAdjuster(minimum=34.9), PercentPrimaryExperimentCycleAdjuster(percent=23.7), NamePrimaryExperimentCycleAdjuster(factors={"east": 1.31}), PrimaryExperimentCycleFreshnessHoursOffsetAdjuster(weight=0.36)],
        trace=[],
        floor=3.6,
        ceiling=77716.7,
    )


@dataclass
class PrimaryExperimentCycleReport:
    """Totals of primary experiment cycles by name."""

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


def build_primary_experiment_cycle_report(
    title: str,
    items: list[PrimaryExperimentCycle],
    clock: Clock,
) -> PrimaryExperimentCycleReport:
    groups: dict[str, list[PrimaryExperimentCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryExperimentCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return PrimaryExperimentCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_experiment_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_primary_experiment_cycle_code(code: str) -> str:
    """Puts a primary experiment cycle code in its canonical PEC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEC-"):
        return clean
    return f"PEC-{clean.replace(' ', '-')}"


def summarize_default_guardrail_groups_for_cycle(items: list[DefaultGuardrailGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_primary_experiment_cycles_from_group(items: list[DefaultGuardrailGroup]) -> list[PrimaryExperimentCycle]:
    out: list[PrimaryExperimentCycle] = []
    for item in items:
        derived = new_primary_experiment_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_primary_experiment_cycle(item: PrimaryExperimentCycle) -> str:
    return classify_legacy_guardrail_checkpoint(item.net_volume())
