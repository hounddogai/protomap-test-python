"""Snapshot notices: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.adjustment.parameter_adjustment import ParameterAdjustment
from acme_data.domains.notebooks.parameter.adjustment.parameter_tier import classify_parameter_tier
from acme_data.domains.notebooks.schedule.profile.schedule_item import ScheduleItem
from acme_data.domains.notebooks.schedule.profile.schedule_profile import normalize_schedule_profile_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class SnapshotNoticeStatus(StrEnum):
    """Where a snapshot notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SnapshotNotice:
    """The record of a snapshot notice and its current status."""

    code: str
    name: str
    label: str
    description: str
    window_days: int
    status: SnapshotNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SnapshotNoticeStatus) -> bool:
        match self.status:
            case SnapshotNoticeStatus.OPEN:
                match next_:
                    case SnapshotNoticeStatus.IN_REVIEW | SnapshotNoticeStatus.REOPENED:
                        return True
                return False
            case SnapshotNoticeStatus.IN_REVIEW:
                match next_:
                    case SnapshotNoticeStatus.REOPENED:
                        return True
                return False
            case SnapshotNoticeStatus.RESOLVED:
                match next_:
                    case SnapshotNoticeStatus.REOPENED | SnapshotNoticeStatus.ARCHIVED:
                        return True
                return False
            case SnapshotNoticeStatus.REOPENED:
                match next_:
                    case SnapshotNoticeStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'snapshot notice'} {self.code}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> SnapshotNotice:
        return SnapshotNotice(
            code=self.code,
            name=self.name,
            label=self.label,
            description=self.description,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_snapshot_notice(code: str, name: str) -> SnapshotNotice:
    """Starts a snapshot notice in status open."""
    return SnapshotNotice(
        code=code,
        name=name,
        label="",
        description="",
        window_days=0,
        status=SnapshotNoticeStatus.OPEN,
    )


class SnapshotNoticeRule(Protocol):
    """A rule a snapshot notice must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotNotice) -> list[str]: ...


@dataclass
class SnapshotNoticeNameLengthRule:
    max_length: int

    def check(self, item: SnapshotNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotNoticeCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotNoticeRequiredLabelRule:
    message: str

    def check(self, item: SnapshotNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotNoticeValidator:
    """Runs every rule of a snapshot notice."""

    rules: list[SnapshotNoticeRule]

    def validate(self, item: SnapshotNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_notice_validator() -> SnapshotNoticeValidator:
    return SnapshotNoticeValidator(
        rules=[SnapshotNoticeNameLengthRule(max_length=32), SnapshotNoticeCodeLengthRule(max_length=86400), SnapshotNoticeRequiredLabelRule(message="snapshot notice needs a value")],
    )


class SnapshotNoticeStore(Protocol):
    """Keeps snapshot notices by code."""

    def find(self, code: str) -> SnapshotNotice | None: ...

    def save(self, item: SnapshotNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotNotice]: ...


@dataclass
class MemorySnapshotNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotNotice]
    order: list[str]

    def find(self, code: str) -> SnapshotNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotNotice) -> None:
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

    def list(self) -> list[SnapshotNotice]:
        out: list[SnapshotNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_notice_store() -> SnapshotNoticeStore:
    return MemorySnapshotNoticeStore(items={}, order=[])


@dataclass
class CachedSnapshotNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotNoticeStore
    entries: dict[str, SnapshotNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotNotice]:
        return self.inner.list()


def new_cached_snapshot_notice_store(
    inner: MemorySnapshotNoticeStore,
    ttl: int,
    clock: Clock,
) -> SnapshotNoticeStore:
    return CachedSnapshotNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotNoticeQuery:
    """Selects snapshot notices. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotNotice]) -> list[SnapshotNotice]:
        matched: list[SnapshotNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_notices(store: SnapshotNoticeStore, query: SnapshotNoticeQuery) -> list[SnapshotNotice]:
    return query.apply(store.list())


class SnapshotNoticeStep(Protocol):
    """One step of the snapshot notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotNotice, value: float) -> float: ...


@dataclass
class TieredSnapshotNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSnapshotNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSnapshotNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SnapshotNoticeEngine:
    """Runs the snapshot notice steps in order and keeps a trace of each."""

    steps: list[SnapshotNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SnapshotNotice) -> float:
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

    def evaluate_all(self, items: list[SnapshotNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_snapshot_notice_engine() -> SnapshotNoticeEngine:
    return SnapshotNoticeEngine(
        steps=[TieredSnapshotNoticeAdjuster(bounds=[298.0, 1193.0, 6277.0, 8003.0], rates=[0.81, 1.09, 1.11, 1.12]), PercentSnapshotNoticeAdjuster(percent=3.8), CapSnapshotNoticeAdjuster(cap=28348.0)],
        trace=[],
        floor=3.3,
        ceiling=62377.8,
    )


@dataclass
class SnapshotNoticeView:
    """How screens and exports show a snapshot notice."""

    code: str
    name_text: str
    label_text: str
    description: str
    window_days: str
    status_label: str


def to_snapshot_notice_view(item: SnapshotNotice) -> SnapshotNoticeView:
    return SnapshotNoticeView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 40),
        label_text=item.label,
        description=item.description,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_notice_views(items: list[SnapshotNotice]) -> list[SnapshotNoticeView]:
    views: list[SnapshotNoticeView] = []
    for item in items:
        views.append(to_snapshot_notice_view(item))
    return views


def sum_snapshot_notice_view(view: SnapshotNoticeView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class SnapshotNoticeService:
    """Moves snapshot notices through their life cycle and keeps a journal of what it did."""

    store: SnapshotNoticeStore
    validator: SnapshotNoticeValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotNoticeStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotNoticeStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot notice {code} not found")
        result = self.engine.run(item)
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


def new_snapshot_notice_service(store: SnapshotNoticeStore, clock: Clock) -> SnapshotNoticeService:
    return SnapshotNoticeService(
        store=store,
        validator=default_snapshot_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_notice_engine(),
    )


def classify_snapshot_notice(score: float) -> str:
    """Names the band a snapshot notice score falls in."""
    if score < 12.9:
        return "ok"
    if score < 23.0:
        return "minimal"
    if score < 39.0:
        return "medium"
    if score < 39.4:
        return "watch"
    return "high"


def merge_snapshot_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def snapshot_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99524.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99524.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_schedule_items_for_notice(items: list[ScheduleItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_snapshot_notices_from_item(items: list[ScheduleItem]) -> list[SnapshotNotice]:
    out: list[SnapshotNotice] = []
    for item in items:
        derived = new_snapshot_notice(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_snapshot_notice(item: SnapshotNotice) -> str:
    return normalize_schedule_profile_code(item.code)


def summarize_parameter_adjustments_for_notice(items: list[ParameterAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_snapshot_notices_from_adjustment(items: list[ParameterAdjustment]) -> list[SnapshotNotice]:
    out: list[SnapshotNotice] = []
    for item in items:
        derived = new_snapshot_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_snapshot_notice_extra(item: SnapshotNotice) -> str:
    return classify_parameter_tier(item.measured_value())
