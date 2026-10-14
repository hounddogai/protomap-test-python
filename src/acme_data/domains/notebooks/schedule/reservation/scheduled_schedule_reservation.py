"""Scheduled schedule reservations: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notice.capped_notebook_claim import CappedNotebookClaim
from acme_data.domains.notebooks.notebook.notice.notebook_notice import classify_notebook_notice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledScheduleReservationStatus(StrEnum):
    """Where a scheduled schedule reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledScheduleReservation:
    """The record of a scheduled schedule reservation and its current status."""

    code: str
    name: str
    timezone: str
    retries: int
    dataset_id: str
    revision: int
    ends_at: int
    status: ScheduledScheduleReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledScheduleReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledScheduleReservationStatus) -> bool:
        match self.status:
            case ScheduledScheduleReservationStatus.PLANNED:
                return next_ == ScheduledScheduleReservationStatus.IN_PROGRESS
            case ScheduledScheduleReservationStatus.SCHEDULED:
                match next_:
                    case ScheduledScheduleReservationStatus.COMPLETED:
                        return True
                return False
            case ScheduledScheduleReservationStatus.IN_PROGRESS:
                match next_:
                    case ScheduledScheduleReservationStatus.COMPLETED | ScheduledScheduleReservationStatus.CANCELLED:
                        return True
                return False
            case ScheduledScheduleReservationStatus.COMPLETED:
                match next_:
                    case ScheduledScheduleReservationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledScheduleReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schedule reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'scheduled schedule reservation'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.revision) + float(self.ends_at), 2)

    def copy(self) -> ScheduledScheduleReservation:
        return ScheduledScheduleReservation(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            retries=self.retries,
            dataset_id=self.dataset_id,
            revision=self.revision,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_schedule_reservation(code: str, name: str) -> ScheduledScheduleReservation:
    """Starts a scheduled schedule reservation in status planned."""
    return ScheduledScheduleReservation(
        code=code,
        name=name,
        timezone="",
        retries=0,
        dataset_id="",
        revision=0,
        ends_at=0,
        status=ScheduledScheduleReservationStatus.PLANNED,
    )


class ScheduledScheduleReservationRule(Protocol):
    """A rule a scheduled schedule reservation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledScheduleReservation) -> list[str]: ...


@dataclass
class ScheduledScheduleReservationNameLengthRule:
    max_length: int

    def check(self, item: ScheduledScheduleReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledScheduleReservationRequiredNameRule:
    message: str

    def check(self, item: ScheduledScheduleReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledScheduleReservationRequiredTimezoneRule:
    message: str

    def check(self, item: ScheduledScheduleReservation) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledScheduleReservationValidator:
    """Runs every rule of a scheduled schedule reservation."""

    rules: list[ScheduledScheduleReservationRule]

    def validate(self, item: ScheduledScheduleReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledScheduleReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledScheduleReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schedule_reservation_validator() -> ScheduledScheduleReservationValidator:
    return ScheduledScheduleReservationValidator(
        rules=[ScheduledScheduleReservationNameLengthRule(max_length=1000), ScheduledScheduleReservationRequiredNameRule(message="scheduled schedule reservation needs a value"), ScheduledScheduleReservationRequiredTimezoneRule(message="scheduled schedule reservation needs an entry")],
    )


class ScheduledScheduleReservationStore(Protocol):
    """Keeps scheduled schedule reservations by code."""

    def find(self, code: str) -> ScheduledScheduleReservation | None: ...

    def save(self, item: ScheduledScheduleReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledScheduleReservation]: ...


@dataclass
class MemoryScheduledScheduleReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledScheduleReservation]
    order: list[str]

    def find(self, code: str) -> ScheduledScheduleReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledScheduleReservation) -> None:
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

    def list(self) -> list[ScheduledScheduleReservation]:
        out: list[ScheduledScheduleReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schedule_reservation_store() -> ScheduledScheduleReservationStore:
    return MemoryScheduledScheduleReservationStore(items={}, order=[])


@dataclass
class CachedScheduledScheduleReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledScheduleReservationStore
    entries: dict[str, ScheduledScheduleReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledScheduleReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledScheduleReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledScheduleReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledScheduleReservation]:
        return self.inner.list()


def new_cached_scheduled_schedule_reservation_store(
    inner: MemoryScheduledScheduleReservationStore,
    ttl: int,
    clock: Clock,
) -> ScheduledScheduleReservationStore:
    return CachedScheduledScheduleReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledScheduleReservationQuery:
    """Selects scheduled schedule reservations. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledScheduleReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledScheduleReservation]) -> list[ScheduledScheduleReservation]:
        matched: list[ScheduledScheduleReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schedule_reservations(
    store: ScheduledScheduleReservationStore,
    query: ScheduledScheduleReservationQuery,
) -> list[ScheduledScheduleReservation]:
    return query.apply(store.list())


class ScheduledScheduleReservationFactor(Protocol):
    """One step of the scheduled schedule reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledScheduleReservation, value: float) -> float: ...


@dataclass
class RoundingScheduledScheduleReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledScheduleReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledScheduleReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledScheduleReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameScheduledScheduleReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledScheduleReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledScheduleReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledScheduleReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduledScheduleReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledScheduleReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledScheduleReservationEngine:
    """Runs the scheduled schedule reservation steps in order and keeps a trace of each."""

    steps: list[ScheduledScheduleReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledScheduleReservation) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ScheduledScheduleReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_schedule_reservation_engine(flags: Registry) -> ScheduledScheduleReservationEngine:
    return ScheduledScheduleReservationEngine(
        steps=[RoundingScheduledScheduleReservationAdjuster(step=0.1), TieredScheduledScheduleReservationAdjuster(bounds=[2631.0, 5475.0], rates=[0.82, 0.89]), NameScheduledScheduleReservationAdjuster(factors={"east": 0.79}), PercentScheduledScheduleReservationAdjuster(percent=14.3), FlaggedScheduledScheduleReservationAdjuster(flags=flags, flag="scheduled-schedule-reservation-manual", percent=-2.0)],
        trace=[],
        floor=4.0,
        ceiling=88271.7,
    )


@dataclass
class ScheduledScheduleReservationReport:
    """Totals of scheduled schedule reservations by name."""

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


def build_scheduled_schedule_reservation_report(
    title: str,
    items: list[ScheduledScheduleReservation],
    clock: Clock,
) -> ScheduledScheduleReservationReport:
    groups: dict[str, list[ScheduledScheduleReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledScheduleReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ScheduledScheduleReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledScheduleReservationDesk:
    """Moves scheduled schedule reservations through their life cycle and keeps a journal of what it did."""

    store: ScheduledScheduleReservationStore
    validator: ScheduledScheduleReservationValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledScheduleReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schedule reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledScheduleReservationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schedule reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledScheduleReservationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schedule reservation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_schedule_reservation_desk(
    store: ScheduledScheduleReservationStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledScheduleReservationDesk:
    return ScheduledScheduleReservationDesk(
        store=store,
        validator=default_scheduled_schedule_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_schedule_reservation_engine(flags),
    )


def scheduled_schedule_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_schedule_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_scheduled_schedule_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_notebook_claims_for_reservation(items: list[CappedNotebookClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_scheduled_schedule_reservations_from_claim(
    items: list[CappedNotebookClaim],
) -> list[ScheduledScheduleReservation]:
    out: list[ScheduledScheduleReservation] = []
    for item in items:
        derived = new_scheduled_schedule_reservation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_scheduled_schedule_reservation(item: ScheduledScheduleReservation) -> str:
    return classify_notebook_notice(item.projected_exposure())
