"""Idle cluster thresholds: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.mapping.warehouse_credit_mapping import WarehouseCreditMapping
from acme_data.domains.costops.warehouse_credit.mapping.warehouse_credit_milestone import (
    classify_warehouse_credit_milestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterThresholdStatus(StrEnum):
    """Where a idle cluster threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class IdleClusterThreshold:
    """One idle cluster threshold, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    batch_size: int
    retries: int
    ratio: float
    schema_version: int
    timezone: str
    status: IdleClusterThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterThresholdStatus) -> bool:
        match self.status:
            case IdleClusterThresholdStatus.PLANNED:
                return next_ == IdleClusterThresholdStatus.SCHEDULED or next_ == IdleClusterThresholdStatus.CANCELLED
            case IdleClusterThresholdStatus.SCHEDULED:
                match next_:
                    case IdleClusterThresholdStatus.CANCELLED:
                        return True
                return False
            case IdleClusterThresholdStatus.IN_PROGRESS:
                match next_:
                    case IdleClusterThresholdStatus.CANCELLED:
                        return True
                return False
            case IdleClusterThresholdStatus.COMPLETED:
                match next_:
                    case IdleClusterThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(float(self.retries) - float(self.batch_size), 2)

    def copy(self) -> IdleClusterThreshold:
        return IdleClusterThreshold(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            retries=self.retries,
            ratio=self.ratio,
            schema_version=self.schema_version,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_idle_cluster_threshold(code: str, title: str) -> IdleClusterThreshold:
    """Starts a idle cluster threshold in status planned."""
    return IdleClusterThreshold(
        code=code,
        title=title,
        owner_team="",
        batch_size=0,
        retries=0,
        ratio=0.0,
        schema_version=0,
        timezone="",
        status=IdleClusterThresholdStatus.PLANNED,
    )


class IdleClusterThresholdRule(Protocol):
    """A rule a idle cluster threshold must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterThreshold) -> list[str]: ...


@dataclass
class IdleClusterThresholdRequiredTitleRule:
    message: str

    def check(self, item: IdleClusterThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterThresholdRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterThresholdOwnerTeamLengthRule:
    max_length: int

    def check(self, item: IdleClusterThreshold) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterThresholdRetriesRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterThreshold) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterThresholdRatioRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterThreshold) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterThresholdValidator:
    """Runs every rule of a idle cluster threshold."""

    rules: list[IdleClusterThresholdRule]

    def validate(self, item: IdleClusterThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_threshold_validator() -> IdleClusterThresholdValidator:
    return IdleClusterThresholdValidator(
        rules=[IdleClusterThresholdRequiredTitleRule(message="idle cluster threshold needs this field"), IdleClusterThresholdRequiredCodeRule(message="idle cluster threshold needs an entry"), IdleClusterThresholdOwnerTeamLengthRule(max_length=32), IdleClusterThresholdRetriesRangeRule(min=255, max=86400), IdleClusterThresholdRatioRangeRule(min=5.1, max=1920.6)],
    )


class IdleClusterThresholdStore(Protocol):
    """Keeps idle cluster thresholds by code."""

    def find(self, code: str) -> IdleClusterThreshold | None: ...

    def save(self, item: IdleClusterThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterThreshold]: ...


@dataclass
class MemoryIdleClusterThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterThreshold]
    order: list[str]

    def find(self, code: str) -> IdleClusterThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterThreshold) -> None:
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

    def list(self) -> list[IdleClusterThreshold]:
        out: list[IdleClusterThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_threshold_store() -> IdleClusterThresholdStore:
    return MemoryIdleClusterThresholdStore(items={}, order=[])


@dataclass
class CachedIdleClusterThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterThresholdStore
    entries: dict[str, IdleClusterThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterThreshold]:
        return self.inner.list()


def new_cached_idle_cluster_threshold_store(
    inner: MemoryIdleClusterThresholdStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterThresholdStore:
    return CachedIdleClusterThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterThresholdQuery:
    """Selects idle cluster thresholds. Empty fields match all."""

    owner_team: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterThreshold) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterThreshold]) -> list[IdleClusterThreshold]:
        matched: list[IdleClusterThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_thresholds(
    store: IdleClusterThresholdStore,
    query: IdleClusterThresholdQuery,
) -> list[IdleClusterThreshold]:
    return query.apply(store.list())


class IdleClusterThresholdStep(Protocol):
    """One step of the idle cluster threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterThreshold, value: float) -> float: ...


@dataclass
class RoundingIdleClusterThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamIdleClusterThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: IdleClusterThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredIdleClusterThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterThresholdEngine:
    """Runs the idle cluster threshold steps in order and keeps a trace of each."""

    steps: list[IdleClusterThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IdleClusterThreshold) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_idle_cluster_threshold_engine() -> IdleClusterThresholdEngine:
    return IdleClusterThresholdEngine(
        steps=[RoundingIdleClusterThresholdAdjuster(step=0.1), OwnerTeamIdleClusterThresholdAdjuster(factors={"retail": 1.19, "central": 1.24, "east": 1.28}), TieredIdleClusterThresholdAdjuster(bounds=[1291.0, 7880.0, 8032.0], rates=[1.18, 1.0, 1.15])],
        trace=[],
        floor=2.9,
        ceiling=93010.5,
    )


@dataclass
class IdleClusterThresholdReport:
    """Totals of idle cluster thresholds by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_idle_cluster_threshold_report(
    title: str,
    items: list[IdleClusterThreshold],
    clock: Clock,
) -> IdleClusterThresholdReport:
    groups: dict[str, list[IdleClusterThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return IdleClusterThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterThresholdService:
    """Moves idle cluster thresholds through their life cycle and keeps a journal of what it did."""

    store: IdleClusterThresholdStore
    validator: IdleClusterThresholdValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterThresholdStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterThresholdStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster threshold {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_idle_cluster_threshold_service(
    store: IdleClusterThresholdStore,
    clock: Clock,
) -> IdleClusterThresholdService:
    return IdleClusterThresholdService(
        store=store,
        validator=default_idle_cluster_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_threshold_engine(),
    )


def idle_cluster_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_idle_cluster_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_warehouse_credit_mappings_for_threshold(items: list[WarehouseCreditMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_idle_cluster_thresholds_from_mapping(items: list[WarehouseCreditMapping]) -> list[IdleClusterThreshold]:
    out: list[IdleClusterThreshold] = []
    for item in items:
        derived = new_idle_cluster_threshold(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_idle_cluster_threshold(item: IdleClusterThreshold) -> str:
    return classify_warehouse_credit_milestone(item.effective_volume())
