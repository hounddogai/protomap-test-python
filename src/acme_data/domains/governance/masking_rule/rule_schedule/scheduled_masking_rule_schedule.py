"""Scheduled masking rule schedules: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledMaskingRuleScheduleStatus(StrEnum):
    """Where a scheduled masking rule schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledMaskingRuleSchedule:
    """A scheduled masking rule schedule as the masking rule team keeps it."""

    code: str
    name: str
    category: str
    segment: str
    reviewer: str
    owner_team: str
    ratio: float
    external_ref: str
    sequence: int
    status: ScheduledMaskingRuleScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMaskingRuleScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMaskingRuleScheduleStatus) -> bool:
        match self.status:
            case ScheduledMaskingRuleScheduleStatus.PLANNED:
                match next_:
                    case ScheduledMaskingRuleScheduleStatus.COMPLETED:
                        return True
                return False
            case ScheduledMaskingRuleScheduleStatus.SCHEDULED:
                return next_ == ScheduledMaskingRuleScheduleStatus.IN_PROGRESS
            case ScheduledMaskingRuleScheduleStatus.IN_PROGRESS:
                return next_ == ScheduledMaskingRuleScheduleStatus.CANCELLED
            case ScheduledMaskingRuleScheduleStatus.COMPLETED:
                return next_ == ScheduledMaskingRuleScheduleStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledMaskingRuleScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled masking rule schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled masking rule schedule'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.sequence) * self.ratio, 2)

    def copy(self) -> ScheduledMaskingRuleSchedule:
        return ScheduledMaskingRuleSchedule(
            code=self.code,
            name=self.name,
            category=self.category,
            segment=self.segment,
            reviewer=self.reviewer,
            owner_team=self.owner_team,
            ratio=self.ratio,
            external_ref=self.external_ref,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_masking_rule_schedule(code: str, name: str) -> ScheduledMaskingRuleSchedule:
    """Starts a scheduled masking rule schedule in status planned."""
    return ScheduledMaskingRuleSchedule(
        code=code,
        name=name,
        category="",
        segment="",
        reviewer="",
        owner_team="",
        ratio=0.0,
        external_ref="",
        sequence=0,
        status=ScheduledMaskingRuleScheduleStatus.PLANNED,
    )


class ScheduledMaskingRuleScheduleRule(Protocol):
    """A rule a scheduled masking rule schedule must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMaskingRuleSchedule) -> list[str]: ...


@dataclass
class ScheduledMaskingRuleScheduleSegmentLengthRule:
    max_length: int

    def check(self, item: ScheduledMaskingRuleSchedule) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMaskingRuleScheduleRequiredSegmentRule:
    message: str

    def check(self, item: ScheduledMaskingRuleSchedule) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMaskingRuleScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledMaskingRuleSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ScheduledMaskingRuleScheduleValidator:
    """Runs every rule of a scheduled masking rule schedule."""

    rules: list[ScheduledMaskingRuleScheduleRule]

    def validate(self, item: ScheduledMaskingRuleSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMaskingRuleSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMaskingRuleSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_masking_rule_schedule_validator() -> ScheduledMaskingRuleScheduleValidator:
    return ScheduledMaskingRuleScheduleValidator(
        rules=[ScheduledMaskingRuleScheduleSegmentLengthRule(max_length=120), ScheduledMaskingRuleScheduleRequiredSegmentRule(message="scheduled masking rule schedule needs an entry"), ScheduledMaskingRuleScheduleAllowedCodeRule(allowed=["tiered", "manual", "adaptive"])],
    )


class ScheduledMaskingRuleScheduleStore(Protocol):
    """Keeps scheduled masking rule schedules by code."""

    def find(self, code: str) -> ScheduledMaskingRuleSchedule | None: ...

    def save(self, item: ScheduledMaskingRuleSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMaskingRuleSchedule]: ...


@dataclass
class MemoryScheduledMaskingRuleScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMaskingRuleSchedule]
    order: list[str]

    def find(self, code: str) -> ScheduledMaskingRuleSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMaskingRuleSchedule) -> None:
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

    def list(self) -> list[ScheduledMaskingRuleSchedule]:
        out: list[ScheduledMaskingRuleSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_masking_rule_schedule_store() -> ScheduledMaskingRuleScheduleStore:
    return MemoryScheduledMaskingRuleScheduleStore(items={}, order=[])


@dataclass
class CachedScheduledMaskingRuleScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMaskingRuleScheduleStore
    entries: dict[str, ScheduledMaskingRuleSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMaskingRuleSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMaskingRuleSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMaskingRuleSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMaskingRuleSchedule]:
        return self.inner.list()


def new_cached_scheduled_masking_rule_schedule_store(
    inner: MemoryScheduledMaskingRuleScheduleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMaskingRuleScheduleStore:
    return CachedScheduledMaskingRuleScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMaskingRuleScheduleQuery:
    """Selects scheduled masking rule schedules. Empty fields match all."""

    category: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMaskingRuleSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMaskingRuleSchedule]) -> list[ScheduledMaskingRuleSchedule]:
        matched: list[ScheduledMaskingRuleSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_masking_rule_schedules(
    store: ScheduledMaskingRuleScheduleStore,
    query: ScheduledMaskingRuleScheduleQuery,
) -> list[ScheduledMaskingRuleSchedule]:
    return query.apply(store.list())


class ScheduledMaskingRuleScheduleFactor(Protocol):
    """One step of the scheduled masking rule schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMaskingRuleSchedule, value: float) -> float: ...


@dataclass
class ScheduledMaskingRuleScheduleSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: ScheduledMaskingRuleSchedule, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class FlaggedScheduledMaskingRuleScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledMaskingRuleSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledMaskingRuleScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledMaskingRuleSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredScheduledMaskingRuleScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledMaskingRuleSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledMaskingRuleScheduleEngine:
    """Runs the scheduled masking rule schedule steps in order and keeps a trace of each."""

    steps: list[ScheduledMaskingRuleScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledMaskingRuleSchedule) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledMaskingRuleSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_masking_rule_schedule_engine(flags: Registry) -> ScheduledMaskingRuleScheduleEngine:
    return ScheduledMaskingRuleScheduleEngine(
        steps=[ScheduledMaskingRuleScheduleSequenceOffsetAdjuster(weight=1.76), FlaggedScheduledMaskingRuleScheduleAdjuster(flags=flags, flag="scheduled-masking-rule-schedule-regional", percent=-9.5), MinimumScheduledMaskingRuleScheduleAdjuster(minimum=21.4), TieredScheduledMaskingRuleScheduleAdjuster(bounds=[1681.0, 7128.0], rates=[1.16, 0.89])],
        trace=[],
        floor=2.9,
        ceiling=27765.7,
    )


@dataclass
class ScheduledMaskingRuleScheduleView:
    """How screens and exports show a scheduled masking rule schedule."""

    code: str
    name_text: str
    category_text: str
    segment: str
    reviewer: str
    owner_team: str
    ratio: str
    external_ref_text: str
    sequence: str
    status_label: str


def to_scheduled_masking_rule_schedule_view(item: ScheduledMaskingRuleSchedule) -> ScheduledMaskingRuleScheduleView:
    return ScheduledMaskingRuleScheduleView(
        code=truncate(item.code, 64),
        name_text=item.name,
        category_text=truncate(item.category, 80),
        segment=truncate(item.segment, 80),
        reviewer=item.reviewer,
        owner_team=item.owner_team,
        ratio=format(item.ratio, ".2f"),
        external_ref_text=item.external_ref,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_masking_rule_schedule_views(
    items: list[ScheduledMaskingRuleSchedule],
) -> list[ScheduledMaskingRuleScheduleView]:
    views: list[ScheduledMaskingRuleScheduleView] = []
    for item in items:
        views.append(to_scheduled_masking_rule_schedule_view(item))
    return views


def sum_scheduled_masking_rule_schedule_view(view: ScheduledMaskingRuleScheduleView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_sequence = int(view.sequence)
    return parsed_ratio + float(parsed_sequence)


def scheduled_masking_rule_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def scheduled_masking_rule_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84342.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84342.0:
            break
        spent += amount
        accepted += 1
    return accepted
