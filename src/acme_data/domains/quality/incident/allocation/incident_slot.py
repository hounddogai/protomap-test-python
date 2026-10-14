"""Incident slots: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentSlotStatus(StrEnum):
    """Where a incident slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IncidentSlot:
    """The record of a incident slot and its current status."""

    code: str
    label: str
    external_ref: str
    name: str
    score: float
    category: str
    status: IncidentSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IncidentSlotStatus) -> bool:
        match self.status:
            case IncidentSlotStatus.NEW:
                return next_ == IncidentSlotStatus.DONE
            case IncidentSlotStatus.QUEUED:
                match next_:
                    case IncidentSlotStatus.DONE:
                        return True
                return False
            case IncidentSlotStatus.RUNNING:
                match next_:
                    case IncidentSlotStatus.DONE | IncidentSlotStatus.FAILED:
                        return True
                return False
            case IncidentSlotStatus.DONE:
                match next_:
                    case IncidentSlotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> IncidentSlot:
        return IncidentSlot(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            name=self.name,
            score=self.score,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_incident_slot(code: str, label: str) -> IncidentSlot:
    """Starts a incident slot in status new."""
    return IncidentSlot(
        code=code,
        label=label,
        external_ref="",
        name="",
        score=0.0,
        category="",
        status=IncidentSlotStatus.NEW,
    )


class IncidentSlotRule(Protocol):
    """A rule a incident slot must pass. Check returns its problems, or none."""

    def check(self, item: IncidentSlot) -> list[str]: ...


@dataclass
class IncidentSlotNameLengthRule:
    max_length: int

    def check(self, item: IncidentSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentSlotRequiredExternalRefRule:
    message: str

    def check(self, item: IncidentSlot) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentSlotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: IncidentSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class IncidentSlotValidator:
    """Runs every rule of a incident slot."""

    rules: list[IncidentSlotRule]

    def validate(self, item: IncidentSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_slot_validator() -> IncidentSlotValidator:
    return IncidentSlotValidator(
        rules=[IncidentSlotNameLengthRule(max_length=16), IncidentSlotRequiredExternalRefRule(message="incident slot needs this field"), IncidentSlotAllowedLabelRule(allowed=[])],
    )


class IncidentSlotStore(Protocol):
    """Keeps incident slots by code."""

    def find(self, code: str) -> IncidentSlot | None: ...

    def save(self, item: IncidentSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentSlot]: ...


@dataclass
class MemoryIncidentSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentSlot]
    order: list[str]

    def find(self, code: str) -> IncidentSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentSlot) -> None:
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

    def list(self) -> list[IncidentSlot]:
        out: list[IncidentSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_slot_store() -> IncidentSlotStore:
    return MemoryIncidentSlotStore(items={}, order=[])


@dataclass
class CachedIncidentSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentSlotStore
    entries: dict[str, IncidentSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentSlot]:
        return self.inner.list()


def new_cached_incident_slot_store(inner: MemoryIncidentSlotStore, ttl: int, clock: Clock) -> IncidentSlotStore:
    return CachedIncidentSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentSlotQuery:
    """Selects incident slots. Empty fields match all."""

    category: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentSlot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentSlot]) -> list[IncidentSlot]:
        matched: list[IncidentSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_slots(store: IncidentSlotStore, query: IncidentSlotQuery) -> list[IncidentSlot]:
    return query.apply(store.list())


class IncidentSlotStep(Protocol):
    """One step of the incident slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentSlot, value: float) -> float: ...


@dataclass
class RoundingIncidentSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedIncidentSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapIncidentSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryIncidentSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: IncidentSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IncidentSlotEngine:
    """Runs the incident slot steps in order and keeps a trace of each."""

    steps: list[IncidentSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: IncidentSlot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_incident_slot_engine(flags: Registry) -> IncidentSlotEngine:
    return IncidentSlotEngine(
        steps=[RoundingIncidentSlotAdjuster(step=0.05), FlaggedIncidentSlotAdjuster(flags=flags, flag="incident-slot-scheduled", percent=-5.0), CapIncidentSlotAdjuster(cap=43524.0), CategoryIncidentSlotAdjuster(factors={"retail": 0.92, "west": 0.98, "south": 1.15})],
        trace=[],
        floor=3.0,
        ceiling=84242.0,
    )


@dataclass
class IncidentSlotView:
    """How screens and exports show a incident slot."""

    code_text: str
    label: str
    external_ref: str
    name: str
    score: str
    category: str
    status_label: str


def to_incident_slot_view(item: IncidentSlot) -> IncidentSlotView:
    return IncidentSlotView(
        code_text=item.code,
        label=item.label,
        external_ref=item.external_ref,
        name=item.name,
        score=format(item.score, ".2f"),
        category=truncate(item.category, 40),
        status_label=f"{item.status}".upper(),
    )


def to_incident_slot_views(items: list[IncidentSlot]) -> list[IncidentSlotView]:
    views: list[IncidentSlotView] = []
    for item in items:
        views.append(to_incident_slot_view(item))
    return views


def sum_incident_slot_view(view: IncidentSlotView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class IncidentSlotReport:
    """Totals of incident slots by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_incident_slot_report(title: str, items: list[IncidentSlot], clock: Clock) -> IncidentSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return IncidentSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def incident_slot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def incident_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
