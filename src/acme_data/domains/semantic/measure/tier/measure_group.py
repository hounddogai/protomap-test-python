"""Measure groups: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_baseline.default_join_path_reservation import (
    DefaultJoinPathReservation,
)
from acme_data.domains.semantic.join_path.path_baseline.scheduled_join_path_profile import (
    classify_scheduled_join_path_profile,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MeasureGroupStatus(StrEnum):
    """Where a measure group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MeasureGroup:
    """A measure group. Its code is unique within a tenant."""

    code: str
    label: str
    notes: str
    duration_minutes: int
    batch_size: int
    rate: float
    timezone: str
    approved: bool
    margin: float
    model_id: str
    status: MeasureGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MeasureGroupStatus) -> bool:
        match self.status:
            case MeasureGroupStatus.IDLE:
                match next_:
                    case MeasureGroupStatus.WARMING | MeasureGroupStatus.STOPPED:
                        return True
                return False
            case MeasureGroupStatus.WARMING:
                match next_:
                    case MeasureGroupStatus.STOPPED:
                        return True
                return False
            case MeasureGroupStatus.READY:
                match next_:
                    case MeasureGroupStatus.DRAINING | MeasureGroupStatus.STOPPED:
                        return True
                return False
            case MeasureGroupStatus.DRAINING:
                return next_ == MeasureGroupStatus.STOPPED
        return False

    def move_to(self, next_: MeasureGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(float(self.duration_minutes) - self.rate, 2)

    def copy(self) -> MeasureGroup:
        return MeasureGroup(
            code=self.code,
            label=self.label,
            notes=self.notes,
            duration_minutes=self.duration_minutes,
            batch_size=self.batch_size,
            rate=self.rate,
            timezone=self.timezone,
            approved=self.approved,
            margin=self.margin,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_measure_group(code: str, label: str) -> MeasureGroup:
    """Starts a measure group in status idle."""
    return MeasureGroup(
        code=code,
        label=label,
        notes="",
        duration_minutes=0,
        batch_size=0,
        rate=0.0,
        timezone="",
        approved=False,
        margin=0.0,
        model_id="",
        status=MeasureGroupStatus.IDLE,
    )


class MeasureGroupRule(Protocol):
    """A rule a measure group must pass. Check returns its problems, or none."""

    def check(self, item: MeasureGroup) -> list[str]: ...


@dataclass
class MeasureGroupRequiredNotesRule:
    message: str

    def check(self, item: MeasureGroup) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureGroupAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: MeasureGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is above maximum"]
        return []


@dataclass
class MeasureGroupDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: MeasureGroup) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class MeasureGroupValidator:
    """Runs every rule of a measure group."""

    rules: list[MeasureGroupRule]

    def validate(self, item: MeasureGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_group_validator() -> MeasureGroupValidator:
    return MeasureGroupValidator(
        rules=[MeasureGroupRequiredNotesRule(message="measure group needs a value"), MeasureGroupAllowedTimezoneRule(allowed=["legacy", "weighted"]), MeasureGroupDurationMinutesRangeRule(min=32, max=32)],
    )


class MeasureGroupStore(Protocol):
    """Keeps measure groups by code."""

    def find(self, code: str) -> MeasureGroup | None: ...

    def save(self, item: MeasureGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureGroup]: ...


@dataclass
class MemoryMeasureGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureGroup]
    order: list[str]

    def find(self, code: str) -> MeasureGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureGroup) -> None:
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

    def list(self) -> list[MeasureGroup]:
        out: list[MeasureGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_group_store() -> MeasureGroupStore:
    return MemoryMeasureGroupStore(items={}, order=[])


@dataclass
class CachedMeasureGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureGroupStore
    entries: dict[str, MeasureGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureGroup]:
        return self.inner.list()


def new_cached_measure_group_store(inner: MemoryMeasureGroupStore, ttl: int, clock: Clock) -> MeasureGroupStore:
    return CachedMeasureGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureGroupQuery:
    """Selects measure groups. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureGroup]) -> list[MeasureGroup]:
        matched: list[MeasureGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_groups(store: MeasureGroupStore, query: MeasureGroupQuery) -> list[MeasureGroup]:
    return query.apply(store.list())


class MeasureGroupStep(Protocol):
    """One step of the measure group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureGroup, value: float) -> float: ...


@dataclass
class LabelMeasureGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: MeasureGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedMeasureGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMeasureGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMeasureGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MeasureGroupRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: MeasureGroup, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class MeasureGroupEngine:
    """Runs the measure group steps in order and keeps a trace of each."""

    steps: list[MeasureGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MeasureGroup) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_measure_group_engine(flags: Registry) -> MeasureGroupEngine:
    return MeasureGroupEngine(
        steps=[LabelMeasureGroupAdjuster(factors={"east": 1.24}), FlaggedMeasureGroupAdjuster(flags=flags, flag="measure-group-adaptive", percent=3.5), RoundingMeasureGroupAdjuster(step=0.5), CapMeasureGroupAdjuster(cap=12222.0), MeasureGroupRateOffsetAdjuster(weight=0.75)],
        trace=[],
        floor=2.8,
        ceiling=22515.0,
    )


@dataclass
class MeasureGroupView:
    """How screens and exports show a measure group."""

    code: str
    label_text: str
    notes: str
    duration_minutes: str
    batch_size_text: str
    rate_text: str
    timezone: str
    approved: str
    margin_text: str
    model_id: str
    status_label: str


def to_measure_group_view(item: MeasureGroup) -> MeasureGroupView:
    return MeasureGroupView(
        code=truncate(item.code, 80),
        label_text=truncate(item.label, 80),
        notes=item.notes,
        duration_minutes=str(item.duration_minutes),
        batch_size_text=str(item.batch_size),
        rate_text=format(item.rate, ".2f"),
        timezone=truncate(item.timezone, 64),
        approved=f"{item.approved}",
        margin_text=format(item.margin, ".2f"),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_measure_group_views(items: list[MeasureGroup]) -> list[MeasureGroupView]:
    views: list[MeasureGroupView] = []
    for item in items:
        views.append(to_measure_group_view(item))
    return views


def sum_measure_group_view(view: MeasureGroupView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_batch_size = int(view.batch_size_text)
    parsed_rate = float(view.rate_text)
    return float(parsed_duration_minutes) + float(parsed_batch_size) + parsed_rate


@dataclass
class MeasureGroupReport:
    """Totals of measure groups by label."""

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


def build_measure_group_report(title: str, items: list[MeasureGroup], clock: Clock) -> MeasureGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return MeasureGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureGroupWorkflow:
    """Moves measure groups through their life cycle and keeps a journal of what it did."""

    store: MeasureGroupStore
    validator: MeasureGroupValidator
    clock: Clock
    journal: list[str]
    engine: MeasureGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure group {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureGroupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureGroupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure group {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_measure_group_workflow(store: MeasureGroupStore, clock: Clock, flags: Registry) -> MeasureGroupWorkflow:
    return MeasureGroupWorkflow(
        store=store,
        validator=default_measure_group_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_group_engine(flags),
    )


def merge_measure_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_measure_group_code(code: str) -> str:
    """Puts a measure group code in its canonical MG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MG-"):
        return clean
    return f"MG-{clean.replace(' ', '-')}"


def measure_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_default_join_path_reservations_for_group(items: list[DefaultJoinPathReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_measure_groups_from_reservation(items: list[DefaultJoinPathReservation]) -> list[MeasureGroup]:
    out: list[MeasureGroup] = []
    for item in items:
        derived = new_measure_group(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_measure_group(item: MeasureGroup) -> str:
    return classify_scheduled_join_path_profile(item.effective_value())
