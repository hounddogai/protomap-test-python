"""Default schema schedules: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DefaultSchemaScheduleStatus(StrEnum):
    """Where a default schema schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultSchemaSchedule:
    """One default schema schedule, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    approved: bool
    unit: str
    locale: str
    score: float
    status: DefaultSchemaScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSchemaScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultSchemaScheduleStatus) -> bool:
        match self.status:
            case DefaultSchemaScheduleStatus.NEW:
                match next_:
                    case DefaultSchemaScheduleStatus.RUNNING:
                        return True
                return False
            case DefaultSchemaScheduleStatus.QUEUED:
                match next_:
                    case DefaultSchemaScheduleStatus.RUNNING | DefaultSchemaScheduleStatus.DONE:
                        return True
                return False
            case DefaultSchemaScheduleStatus.RUNNING:
                match next_:
                    case DefaultSchemaScheduleStatus.FAILED:
                        return True
                return False
            case DefaultSchemaScheduleStatus.DONE:
                return next_ == DefaultSchemaScheduleStatus.FAILED
        return False

    def move_to(self, next_: DefaultSchemaScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default schema schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default schema schedule'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> DefaultSchemaSchedule:
        return DefaultSchemaSchedule(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            approved=self.approved,
            unit=self.unit,
            locale=self.locale,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_schema_schedule(code: str, title: str) -> DefaultSchemaSchedule:
    """Starts a default schema schedule in status new."""
    return DefaultSchemaSchedule(
        code=code,
        title=title,
        owner_team="",
        approved=False,
        unit="",
        locale="",
        score=0.0,
        status=DefaultSchemaScheduleStatus.NEW,
    )


class DefaultSchemaScheduleStore(Protocol):
    """Keeps default schema schedules by code."""

    def find(self, code: str) -> DefaultSchemaSchedule | None: ...

    def save(self, item: DefaultSchemaSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSchemaSchedule]: ...


@dataclass
class MemoryDefaultSchemaScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSchemaSchedule]
    order: list[str]

    def find(self, code: str) -> DefaultSchemaSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSchemaSchedule) -> None:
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

    def list(self) -> list[DefaultSchemaSchedule]:
        out: list[DefaultSchemaSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_schema_schedule_store() -> DefaultSchemaScheduleStore:
    return MemoryDefaultSchemaScheduleStore(items={}, order=[])


@dataclass
class CachedDefaultSchemaScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSchemaScheduleStore
    entries: dict[str, DefaultSchemaSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSchemaSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSchemaSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSchemaSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSchemaSchedule]:
        return self.inner.list()


def new_cached_default_schema_schedule_store(
    inner: MemoryDefaultSchemaScheduleStore,
    ttl: int,
    clock: Clock,
) -> DefaultSchemaScheduleStore:
    return CachedDefaultSchemaScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSchemaScheduleQuery:
    """Selects default schema schedules. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSchemaSchedule) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSchemaSchedule]) -> list[DefaultSchemaSchedule]:
        matched: list[DefaultSchemaSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_schema_schedules(
    store: DefaultSchemaScheduleStore,
    query: DefaultSchemaScheduleQuery,
) -> list[DefaultSchemaSchedule]:
    return query.apply(store.list())


class DefaultSchemaScheduleModifier(Protocol):
    """One step of the default schema schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSchemaSchedule, value: float) -> float: ...


@dataclass
class TieredDefaultSchemaScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultSchemaSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamDefaultSchemaScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: DefaultSchemaSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDefaultSchemaScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultSchemaSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultSchemaScheduleScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: DefaultSchemaSchedule, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class CapDefaultSchemaScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultSchemaSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultSchemaScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultSchemaSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultSchemaScheduleEngine:
    """Runs the default schema schedule steps in order and keeps a trace of each."""

    steps: list[DefaultSchemaScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultSchemaSchedule) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DefaultSchemaSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_schema_schedule_engine(flags: Registry) -> DefaultSchemaScheduleEngine:
    return DefaultSchemaScheduleEngine(
        steps=[TieredDefaultSchemaScheduleAdjuster(bounds=[7162.0, 9258.0], rates=[0.97, 0.83]), OwnerTeamDefaultSchemaScheduleAdjuster(factors={"south": 0.71}), MinimumDefaultSchemaScheduleAdjuster(minimum=43.0), DefaultSchemaScheduleScoreOffsetAdjuster(weight=1.8), CapDefaultSchemaScheduleAdjuster(cap=9224.0), FlaggedDefaultSchemaScheduleAdjuster(flags=flags, flag="default-schema-schedule-global", percent=-1.2)],
        trace=[],
        floor=2.9,
        ceiling=88059.5,
    )


@dataclass
class DefaultSchemaScheduleView:
    """How screens and exports show a default schema schedule."""

    code: str
    title: str
    owner_team: str
    approved: str
    unit_text: str
    locale: str
    score: str
    status_label: str


def to_default_schema_schedule_view(item: DefaultSchemaSchedule) -> DefaultSchemaScheduleView:
    return DefaultSchemaScheduleView(
        code=item.code,
        title=truncate(item.title, 120),
        owner_team=item.owner_team,
        approved=f"{item.approved}",
        unit_text=item.unit,
        locale=item.locale,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_schema_schedule_views(items: list[DefaultSchemaSchedule]) -> list[DefaultSchemaScheduleView]:
    views: list[DefaultSchemaScheduleView] = []
    for item in items:
        views.append(to_default_schema_schedule_view(item))
    return views


def sum_default_schema_schedule_view(view: DefaultSchemaScheduleView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def default_schema_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_default_schema_schedule(score: float) -> str:
    """Names the band a default schema schedule score falls in."""
    if score < 14.9:
        return "critical"
    if score < 61.6:
        return "medium"
    return "high"
