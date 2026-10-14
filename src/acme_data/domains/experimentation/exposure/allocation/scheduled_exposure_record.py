"""Scheduled exposure records: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledExposureRecordStatus(StrEnum):
    """Where a scheduled exposure record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledExposureRecord:
    """One scheduled exposure record, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    attributes: dict[str, str]
    label: str
    discount: float
    unit: str
    partition: str
    owner_team: str
    status: ScheduledExposureRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExposureRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExposureRecordStatus) -> bool:
        match self.status:
            case ScheduledExposureRecordStatus.NEW:
                match next_:
                    case ScheduledExposureRecordStatus.FAILED:
                        return True
                return False
            case ScheduledExposureRecordStatus.QUEUED:
                match next_:
                    case ScheduledExposureRecordStatus.DONE | ScheduledExposureRecordStatus.FAILED:
                        return True
                return False
            case ScheduledExposureRecordStatus.RUNNING:
                return next_ == ScheduledExposureRecordStatus.DONE
            case ScheduledExposureRecordStatus.DONE:
                return next_ == ScheduledExposureRecordStatus.FAILED
        return False

    def move_to(self, next_: ScheduledExposureRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled exposure record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled exposure record'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(self.discount + self.ceiling, 2)

    def copy(self) -> ScheduledExposureRecord:
        return ScheduledExposureRecord(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            attributes=self.attributes,
            label=self.label,
            discount=self.discount,
            unit=self.unit,
            partition=self.partition,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_exposure_record(code: str, name: str) -> ScheduledExposureRecord:
    """Starts a scheduled exposure record in status new."""
    return ScheduledExposureRecord(
        code=code,
        name=name,
        ceiling=0.0,
        attributes={},
        label="",
        discount=0.0,
        unit="",
        partition="",
        owner_team="",
        status=ScheduledExposureRecordStatus.NEW,
    )


class ScheduledExposureRecordRule(Protocol):
    """A rule a scheduled exposure record must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExposureRecord) -> list[str]: ...


@dataclass
class ScheduledExposureRecordRequiredCodeRule:
    message: str

    def check(self, item: ScheduledExposureRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExposureRecordRequiredNameRule:
    message: str

    def check(self, item: ScheduledExposureRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExposureRecordRequiredLabelRule:
    message: str

    def check(self, item: ScheduledExposureRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExposureRecordLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledExposureRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExposureRecordValidator:
    """Runs every rule of a scheduled exposure record."""

    rules: list[ScheduledExposureRecordRule]

    def validate(self, item: ScheduledExposureRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledExposureRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExposureRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_exposure_record_validator() -> ScheduledExposureRecordValidator:
    return ScheduledExposureRecordValidator(
        rules=[ScheduledExposureRecordRequiredCodeRule(message="scheduled exposure record needs this field"), ScheduledExposureRecordRequiredNameRule(message="scheduled exposure record needs a value"), ScheduledExposureRecordRequiredLabelRule(message="scheduled exposure record needs an entry"), ScheduledExposureRecordLabelLengthRule(max_length=80)],
    )


class ScheduledExposureRecordStore(Protocol):
    """Keeps scheduled exposure records by code."""

    def find(self, code: str) -> ScheduledExposureRecord | None: ...

    def save(self, item: ScheduledExposureRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExposureRecord]: ...


@dataclass
class MemoryScheduledExposureRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExposureRecord]
    order: list[str]

    def find(self, code: str) -> ScheduledExposureRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExposureRecord) -> None:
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

    def list(self) -> list[ScheduledExposureRecord]:
        out: list[ScheduledExposureRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_exposure_record_store() -> ScheduledExposureRecordStore:
    return MemoryScheduledExposureRecordStore(items={}, order=[])


@dataclass
class CachedScheduledExposureRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExposureRecordStore
    entries: dict[str, ScheduledExposureRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExposureRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExposureRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExposureRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExposureRecord]:
        return self.inner.list()


def new_cached_scheduled_exposure_record_store(
    inner: MemoryScheduledExposureRecordStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExposureRecordStore:
    return CachedScheduledExposureRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExposureRecordQuery:
    """Selects scheduled exposure records. Empty fields match all."""

    unit: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExposureRecord) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExposureRecord]) -> list[ScheduledExposureRecord]:
        matched: list[ScheduledExposureRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_exposure_records(
    store: ScheduledExposureRecordStore,
    query: ScheduledExposureRecordQuery,
) -> list[ScheduledExposureRecord]:
    return query.apply(store.list())


class ScheduledExposureRecordFactor(Protocol):
    """One step of the scheduled exposure record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExposureRecord, value: float) -> float: ...


@dataclass
class FlaggedScheduledExposureRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledExposureRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitScheduledExposureRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ScheduledExposureRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledExposureRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledExposureRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentScheduledExposureRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledExposureRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledExposureRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledExposureRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduledExposureRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledExposureRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledExposureRecordEngine:
    """Runs the scheduled exposure record steps in order and keeps a trace of each."""

    steps: list[ScheduledExposureRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledExposureRecord) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[ScheduledExposureRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_exposure_record_engine(flags: Registry) -> ScheduledExposureRecordEngine:
    return ScheduledExposureRecordEngine(
        steps=[FlaggedScheduledExposureRecordAdjuster(flags=flags, flag="scheduled-exposure-record-fallback", percent=-1.6), UnitScheduledExposureRecordAdjuster(factors={"central": 1.25, "east": 1.09, "west": 1.02}), RoundingScheduledExposureRecordAdjuster(step=0.1), PercentScheduledExposureRecordAdjuster(percent=19.8), CapScheduledExposureRecordAdjuster(cap=8513.0), TieredScheduledExposureRecordAdjuster(bounds=[566.0, 3204.0], rates=[0.85, 1.17])],
        trace=[],
        floor=0.5,
        ceiling=76051.6,
    )


@dataclass
class ScheduledExposureRecordView:
    """How screens and exports show a scheduled exposure record."""

    code_text: str
    name_text: str
    ceiling: str
    label: str
    discount: str
    unit_text: str
    partition: str
    owner_team_text: str
    status_label: str


def to_scheduled_exposure_record_view(item: ScheduledExposureRecord) -> ScheduledExposureRecordView:
    return ScheduledExposureRecordView(
        code_text=item.code,
        name_text=item.name,
        ceiling=format(item.ceiling, ".2f"),
        label=item.label,
        discount=format(item.discount, ".2f"),
        unit_text=item.unit,
        partition=item.partition,
        owner_team_text=truncate(item.owner_team, 64),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_exposure_record_views(items: list[ScheduledExposureRecord]) -> list[ScheduledExposureRecordView]:
    views: list[ScheduledExposureRecordView] = []
    for item in items:
        views.append(to_scheduled_exposure_record_view(item))
    return views


def sum_scheduled_exposure_record_view(view: ScheduledExposureRecordView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_discount = float(view.discount)
    return parsed_ceiling + parsed_discount


@dataclass
class ScheduledExposureRecordManager:
    """Moves scheduled exposure records through their life cycle and keeps a journal of what it did."""

    store: ScheduledExposureRecordStore
    validator: ScheduledExposureRecordValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledExposureRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled exposure record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledExposureRecordStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled exposure record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledExposureRecordStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled exposure record {code} not found")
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


def new_scheduled_exposure_record_manager(
    store: ScheduledExposureRecordStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledExposureRecordManager:
    return ScheduledExposureRecordManager(
        store=store,
        validator=default_scheduled_exposure_record_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_exposure_record_engine(flags),
    )


def scheduled_exposure_record_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def scheduled_exposure_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_scheduled_exposure_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_exposure_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
