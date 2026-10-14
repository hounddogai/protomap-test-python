"""Scheduled retention groups: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledRetentionGroupStatus(StrEnum):
    """Where a scheduled retention group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledRetentionGroup:
    """One scheduled retention group, with what the planners need to act on it."""

    code: str
    label: str
    threshold: float
    region: str
    minimum: float
    summary: str
    revision: int
    checksum: str
    ratio: float
    partition: str
    status: ScheduledRetentionGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledRetentionGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledRetentionGroupStatus) -> bool:
        match self.status:
            case ScheduledRetentionGroupStatus.IDLE:
                match next_:
                    case ScheduledRetentionGroupStatus.READY | ScheduledRetentionGroupStatus.STOPPED:
                        return True
                return False
            case ScheduledRetentionGroupStatus.WARMING:
                return next_ == ScheduledRetentionGroupStatus.DRAINING
            case ScheduledRetentionGroupStatus.READY:
                return next_ == ScheduledRetentionGroupStatus.DRAINING or next_ == ScheduledRetentionGroupStatus.STOPPED
            case ScheduledRetentionGroupStatus.DRAINING:
                return next_ == ScheduledRetentionGroupStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledRetentionGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled retention group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'scheduled retention group'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.minimum - float(self.revision), 2)

    def copy(self) -> ScheduledRetentionGroup:
        return ScheduledRetentionGroup(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            region=self.region,
            minimum=self.minimum,
            summary=self.summary,
            revision=self.revision,
            checksum=self.checksum,
            ratio=self.ratio,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_retention_group(code: str, label: str) -> ScheduledRetentionGroup:
    """Starts a scheduled retention group in status idle."""
    return ScheduledRetentionGroup(
        code=code,
        label=label,
        threshold=0.0,
        region="",
        minimum=0.0,
        summary="",
        revision=0,
        checksum="",
        ratio=0.0,
        partition="",
        status=ScheduledRetentionGroupStatus.IDLE,
    )


class ScheduledRetentionGroupRule(Protocol):
    """A rule a scheduled retention group must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledRetentionGroup) -> list[str]: ...


@dataclass
class ScheduledRetentionGroupThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledRetentionGroup) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ScheduledRetentionGroupRequiredCodeRule:
    message: str

    def check(self, item: ScheduledRetentionGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledRetentionGroupRequiredRegionRule:
    message: str

    def check(self, item: ScheduledRetentionGroup) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledRetentionGroupValidator:
    """Runs every rule of a scheduled retention group."""

    rules: list[ScheduledRetentionGroupRule]

    def validate(self, item: ScheduledRetentionGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledRetentionGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledRetentionGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_retention_group_validator() -> ScheduledRetentionGroupValidator:
    return ScheduledRetentionGroupValidator(
        rules=[ScheduledRetentionGroupThresholdRangeRule(min=2.9, max=1845.5), ScheduledRetentionGroupRequiredCodeRule(message="scheduled retention group needs this field"), ScheduledRetentionGroupRequiredRegionRule(message="scheduled retention group needs an entry")],
    )


class ScheduledRetentionGroupStore(Protocol):
    """Keeps scheduled retention groups by code."""

    def find(self, code: str) -> ScheduledRetentionGroup | None: ...

    def save(self, item: ScheduledRetentionGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledRetentionGroup]: ...


@dataclass
class MemoryScheduledRetentionGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledRetentionGroup]
    order: list[str]

    def find(self, code: str) -> ScheduledRetentionGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledRetentionGroup) -> None:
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

    def list(self) -> list[ScheduledRetentionGroup]:
        out: list[ScheduledRetentionGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_retention_group_store() -> ScheduledRetentionGroupStore:
    return MemoryScheduledRetentionGroupStore(items={}, order=[])


@dataclass
class CachedScheduledRetentionGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledRetentionGroupStore
    entries: dict[str, ScheduledRetentionGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledRetentionGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledRetentionGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledRetentionGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledRetentionGroup]:
        return self.inner.list()


def new_cached_scheduled_retention_group_store(
    inner: MemoryScheduledRetentionGroupStore,
    ttl: int,
    clock: Clock,
) -> ScheduledRetentionGroupStore:
    return CachedScheduledRetentionGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledRetentionGroupQuery:
    """Selects scheduled retention groups. Empty fields match all."""

    region: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledRetentionGroup) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledRetentionGroup]) -> list[ScheduledRetentionGroup]:
        matched: list[ScheduledRetentionGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_retention_groups(
    store: ScheduledRetentionGroupStore,
    query: ScheduledRetentionGroupQuery,
) -> list[ScheduledRetentionGroup]:
    return query.apply(store.list())


class ScheduledRetentionGroupModifier(Protocol):
    """One step of the scheduled retention group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledRetentionGroup, value: float) -> float: ...


@dataclass
class ScheduledRetentionGroupRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ScheduledRetentionGroup, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedScheduledRetentionGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledRetentionGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledRetentionGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledRetentionGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledRetentionGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledRetentionGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledRetentionGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledRetentionGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledRetentionGroupEngine:
    """Runs the scheduled retention group steps in order and keeps a trace of each."""

    steps: list[ScheduledRetentionGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledRetentionGroup) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledRetentionGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_retention_group_engine(flags: Registry) -> ScheduledRetentionGroupEngine:
    return ScheduledRetentionGroupEngine(
        steps=[ScheduledRetentionGroupRevisionOffsetAdjuster(weight=0.62), FlaggedScheduledRetentionGroupAdjuster(flags=flags, flag="scheduled-retention-group-global", percent=-9.2), TieredScheduledRetentionGroupAdjuster(bounds=[2092.0, 3398.0, 9391.0, 9640.0], rates=[0.87, 0.86, 1.1, 0.87]), CapScheduledRetentionGroupAdjuster(cap=31449.0), MinimumScheduledRetentionGroupAdjuster(minimum=47.1)],
        trace=[],
        floor=1.5,
        ceiling=38085.4,
    )


@dataclass
class ScheduledRetentionGroupReport:
    """Totals of scheduled retention groups by region."""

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


def build_scheduled_retention_group_report(
    title: str,
    items: list[ScheduledRetentionGroup],
    clock: Clock,
) -> ScheduledRetentionGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledRetentionGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_retention_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_retention_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
