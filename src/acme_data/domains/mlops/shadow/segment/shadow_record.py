"""Shadow records: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.reservation.rollback_reservation import RollbackReservation
from acme_data.domains.mlops.rollback.reservation.weighted_rollback_schedule import (
    weighted_rollback_schedule_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ShadowRecordStatus(StrEnum):
    """Where a shadow record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ShadowRecord:
    """A shadow record. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    active: bool
    maximum: float
    bytes_scanned: int
    job_id: str
    status: ShadowRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ShadowRecordStatus) -> bool:
        match self.status:
            case ShadowRecordStatus.OPEN:
                match next_:
                    case ShadowRecordStatus.RESOLVED:
                        return True
                return False
            case ShadowRecordStatus.IN_REVIEW:
                match next_:
                    case ShadowRecordStatus.REOPENED | ShadowRecordStatus.ARCHIVED:
                        return True
                return False
            case ShadowRecordStatus.RESOLVED:
                match next_:
                    case ShadowRecordStatus.REOPENED | ShadowRecordStatus.ARCHIVED:
                        return True
                return False
            case ShadowRecordStatus.REOPENED:
                return next_ == ShadowRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: ShadowRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'shadow record'} {self.code}"

    def net_total(self) -> float:
        return round(self.maximum + float(self.bytes_scanned), 2)

    def copy(self) -> ShadowRecord:
        return ShadowRecord(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            active=self.active,
            maximum=self.maximum,
            bytes_scanned=self.bytes_scanned,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_shadow_record(code: str, label: str) -> ShadowRecord:
    """Starts a shadow record in status open."""
    return ShadowRecord(
        code=code,
        label=label,
        ratio=0.0,
        active=False,
        maximum=0.0,
        bytes_scanned=0,
        job_id="",
        status=ShadowRecordStatus.OPEN,
    )


class ShadowRecordRule(Protocol):
    """A rule a shadow record must pass. Check returns its problems, or none."""

    def check(self, item: ShadowRecord) -> list[str]: ...


@dataclass
class ShadowRecordRequiredLabelRule:
    message: str

    def check(self, item: ShadowRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowRecordRequiredJobIdRule:
    message: str

    def check(self, item: ShadowRecord) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowRecordBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ShadowRecord) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ShadowRecordCodeLengthRule:
    max_length: int

    def check(self, item: ShadowRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowRecordAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ShadowRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ShadowRecordLabelLengthRule:
    max_length: int

    def check(self, item: ShadowRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowRecordValidator:
    """Runs every rule of a shadow record."""

    rules: list[ShadowRecordRule]

    def validate(self, item: ShadowRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_record_validator() -> ShadowRecordValidator:
    return ShadowRecordValidator(
        rules=[ShadowRecordRequiredLabelRule(message="shadow record needs an entry"), ShadowRecordRequiredJobIdRule(message="shadow record needs an entry"), ShadowRecordBytesScannedRangeRule(min=16, max=86400), ShadowRecordCodeLengthRule(max_length=255), ShadowRecordAllowedLabelRule(allowed=["default", "default", "adaptive"]), ShadowRecordLabelLengthRule(max_length=1000)],
    )


class ShadowRecordStore(Protocol):
    """Keeps shadow records by code."""

    def find(self, code: str) -> ShadowRecord | None: ...

    def save(self, item: ShadowRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowRecord]: ...


@dataclass
class MemoryShadowRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowRecord]
    order: list[str]

    def find(self, code: str) -> ShadowRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowRecord) -> None:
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

    def list(self) -> list[ShadowRecord]:
        out: list[ShadowRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_record_store() -> ShadowRecordStore:
    return MemoryShadowRecordStore(items={}, order=[])


@dataclass
class CachedShadowRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowRecordStore
    entries: dict[str, ShadowRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowRecord]:
        return self.inner.list()


def new_cached_shadow_record_store(inner: MemoryShadowRecordStore, ttl: int, clock: Clock) -> ShadowRecordStore:
    return CachedShadowRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowRecordQuery:
    """Selects shadow records. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowRecord]) -> list[ShadowRecord]:
        matched: list[ShadowRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_records(store: ShadowRecordStore, query: ShadowRecordQuery) -> list[ShadowRecord]:
    return query.apply(store.list())


class ShadowRecordFactor(Protocol):
    """One step of the shadow record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowRecord, value: float) -> float: ...


@dataclass
class LabelShadowRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ShadowRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentShadowRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ShadowRecordBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ShadowRecord, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredShadowRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ShadowRecordEngine:
    """Runs the shadow record steps in order and keeps a trace of each."""

    steps: list[ShadowRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ShadowRecord) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_shadow_record_engine() -> ShadowRecordEngine:
    return ShadowRecordEngine(
        steps=[LabelShadowRecordAdjuster(factors={"retail": 1.15}), PercentShadowRecordAdjuster(percent=-13.6), ShadowRecordBytesScannedOffsetAdjuster(weight=1.65), TieredShadowRecordAdjuster(bounds=[1866.0, 6302.0, 6966.0], rates=[0.89, 1.19, 1.13])],
        trace=[],
        floor=3.4,
        ceiling=1837.1,
    )


@dataclass
class ShadowRecordView:
    """How screens and exports show a shadow record."""

    code: str
    label: str
    ratio: str
    active_text: str
    maximum: str
    bytes_scanned: str
    job_id: str
    status_label: str


def to_shadow_record_view(item: ShadowRecord) -> ShadowRecordView:
    return ShadowRecordView(
        code=truncate(item.code, 40),
        label=item.label,
        ratio=format(item.ratio, ".2f"),
        active_text=f"{item.active}",
        maximum=format(item.maximum, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_shadow_record_views(items: list[ShadowRecord]) -> list[ShadowRecordView]:
    views: list[ShadowRecordView] = []
    for item in items:
        views.append(to_shadow_record_view(item))
    return views


def sum_shadow_record_view(view: ShadowRecordView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_maximum = float(view.maximum)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_ratio + parsed_maximum + float(parsed_bytes_scanned)


def probe_shadow_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_shadow_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rollback_reservations_for_record(items: list[RollbackReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_shadow_records_from_reservation(items: list[RollbackReservation]) -> list[ShadowRecord]:
    out: list[ShadowRecord] = []
    for item in items:
        derived = new_shadow_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_shadow_record(item: ShadowRecord) -> str:
    return weighted_rollback_schedule_bucket(item.net_total())
