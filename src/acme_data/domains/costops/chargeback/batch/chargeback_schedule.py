"""Chargeback schedules: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackScheduleStatus(StrEnum):
    """Where a chargeback schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ChargebackSchedule:
    """The record of a chargeback schedule and its current status."""

    code: str
    label: str
    grace_days: int
    version: int
    priority: int
    ratio: float
    starts_at: int
    accuracy: float
    owner_team: str
    status: ChargebackScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ChargebackScheduleStatus) -> bool:
        match self.status:
            case ChargebackScheduleStatus.DRAFT:
                match next_:
                    case ChargebackScheduleStatus.PENDING | ChargebackScheduleStatus.ACTIVE:
                        return True
                return False
            case ChargebackScheduleStatus.PENDING:
                return next_ == ChargebackScheduleStatus.SUSPENDED or next_ == ChargebackScheduleStatus.CLOSED
            case ChargebackScheduleStatus.ACTIVE:
                return next_ == ChargebackScheduleStatus.CLOSED
            case ChargebackScheduleStatus.SUSPENDED:
                return next_ == ChargebackScheduleStatus.CLOSED
        return False

    def move_to(self, next_: ChargebackScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(self.ratio + float(self.grace_days), 2)

    def copy(self) -> ChargebackSchedule:
        return ChargebackSchedule(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            version=self.version,
            priority=self.priority,
            ratio=self.ratio,
            starts_at=self.starts_at,
            accuracy=self.accuracy,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_chargeback_schedule(code: str, label: str) -> ChargebackSchedule:
    """Starts a chargeback schedule in status draft."""
    return ChargebackSchedule(
        code=code,
        label=label,
        grace_days=0,
        version=0,
        priority=0,
        ratio=0.0,
        starts_at=0,
        accuracy=0.0,
        owner_team="",
        status=ChargebackScheduleStatus.DRAFT,
    )


class ChargebackScheduleRule(Protocol):
    """A rule a chargeback schedule must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackSchedule) -> list[str]: ...


@dataclass
class ChargebackScheduleRequiredCodeRule:
    message: str

    def check(self, item: ChargebackSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackScheduleRequiredLabelRule:
    message: str

    def check(self, item: ChargebackSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackScheduleCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackScheduleVersionRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackSchedule) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ChargebackScheduleValidator:
    """Runs every rule of a chargeback schedule."""

    rules: list[ChargebackScheduleRule]

    def validate(self, item: ChargebackSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_schedule_validator() -> ChargebackScheduleValidator:
    return ChargebackScheduleValidator(
        rules=[ChargebackScheduleRequiredCodeRule(message="chargeback schedule needs this field"), ChargebackScheduleRequiredLabelRule(message="chargeback schedule needs a value"), ChargebackScheduleCodeLengthRule(max_length=32), ChargebackScheduleVersionRangeRule(min=120, max=3600)],
    )


class ChargebackScheduleStore(Protocol):
    """Keeps chargeback schedules by code."""

    def find(self, code: str) -> ChargebackSchedule | None: ...

    def save(self, item: ChargebackSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackSchedule]: ...


@dataclass
class MemoryChargebackScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackSchedule]
    order: list[str]

    def find(self, code: str) -> ChargebackSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackSchedule) -> None:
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

    def list(self) -> list[ChargebackSchedule]:
        out: list[ChargebackSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_schedule_store() -> ChargebackScheduleStore:
    return MemoryChargebackScheduleStore(items={}, order=[])


@dataclass
class CachedChargebackScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackScheduleStore
    entries: dict[str, ChargebackSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackSchedule]:
        return self.inner.list()


def new_cached_chargeback_schedule_store(
    inner: MemoryChargebackScheduleStore,
    ttl: int,
    clock: Clock,
) -> ChargebackScheduleStore:
    return CachedChargebackScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackScheduleQuery:
    """Selects chargeback schedules. Empty fields match all."""

    owner_team: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackSchedule) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackSchedule]) -> list[ChargebackSchedule]:
        matched: list[ChargebackSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_schedules(
    store: ChargebackScheduleStore,
    query: ChargebackScheduleQuery,
) -> list[ChargebackSchedule]:
    return query.apply(store.list())


class ChargebackScheduleStep(Protocol):
    """One step of the chargeback schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackSchedule, value: float) -> float: ...


@dataclass
class FlaggedChargebackScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapChargebackScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingChargebackScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumChargebackScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentChargebackScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredChargebackScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChargebackScheduleEngine:
    """Runs the chargeback schedule steps in order and keeps a trace of each."""

    steps: list[ChargebackScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackSchedule) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_schedule_engine(flags: Registry) -> ChargebackScheduleEngine:
    return ChargebackScheduleEngine(
        steps=[FlaggedChargebackScheduleAdjuster(flags=flags, flag="chargeback-schedule-pending", percent=-9.9), CapChargebackScheduleAdjuster(cap=33899.0), RoundingChargebackScheduleAdjuster(step=0.25), MinimumChargebackScheduleAdjuster(minimum=0.9), PercentChargebackScheduleAdjuster(percent=14.0), TieredChargebackScheduleAdjuster(bounds=[3864.0, 4708.0, 7249.0], rates=[1.08, 1.01, 0.99])],
        trace=[],
        floor=1.7,
        ceiling=44218.2,
    )


@dataclass
class ChargebackScheduleView:
    """How screens and exports show a chargeback schedule."""

    code: str
    label_text: str
    grace_days: str
    version: str
    priority: str
    ratio: str
    starts_at: str
    accuracy: str
    owner_team_text: str
    status_label: str


def to_chargeback_schedule_view(item: ChargebackSchedule) -> ChargebackScheduleView:
    return ChargebackScheduleView(
        code=item.code,
        label_text=truncate(item.label, 80),
        grace_days=str(item.grace_days),
        version=str(item.version),
        priority=str(item.priority),
        ratio=format(item.ratio, ".2f"),
        starts_at=str(item.starts_at),
        accuracy=format(item.accuracy, ".2f"),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_schedule_views(items: list[ChargebackSchedule]) -> list[ChargebackScheduleView]:
    views: list[ChargebackScheduleView] = []
    for item in items:
        views.append(to_chargeback_schedule_view(item))
    return views


def sum_chargeback_schedule_view(view: ChargebackScheduleView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_version = int(view.version)
    parsed_priority = int(view.priority)
    return float(parsed_grace_days) + float(parsed_version) + float(parsed_priority)


@dataclass
class ChargebackScheduleReport:
    """Totals of chargeback schedules by owner team."""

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


def build_chargeback_schedule_report(
    title: str,
    items: list[ChargebackSchedule],
    clock: Clock,
) -> ChargebackScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ChargebackScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_chargeback_schedule(score: float) -> str:
    """Names the band a chargeback schedule score falls in."""
    if score < 5.6:
        return "critical"
    if score < 45.5:
        return "ok"
    if score < 93.5:
        return "minimal"
    return "elevated"


def chargeback_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def chargeback_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_chargeback_schedule_code(code: str) -> str:
    """Puts a chargeback schedule code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"
