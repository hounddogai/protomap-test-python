"""Batched audit reservations: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class BatchedAuditReservationStatus(StrEnum):
    """Where a batched audit reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedAuditReservation:
    """The record of a batched audit reservation and its current status."""

    code: str
    title: str
    model_id: str
    row_count: int
    phone: str
    threshold: float
    reviewer: str
    duration_minutes: int
    version: int
    starts_at: int
    watermark: int
    status: BatchedAuditReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAuditReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedAuditReservationStatus) -> bool:
        match self.status:
            case BatchedAuditReservationStatus.NEW:
                match next_:
                    case BatchedAuditReservationStatus.QUEUED:
                        return True
                return False
            case BatchedAuditReservationStatus.QUEUED:
                return next_ == BatchedAuditReservationStatus.FAILED
            case BatchedAuditReservationStatus.RUNNING:
                return next_ == BatchedAuditReservationStatus.DONE or next_ == BatchedAuditReservationStatus.FAILED
            case BatchedAuditReservationStatus.DONE:
                return next_ == BatchedAuditReservationStatus.FAILED
        return False

    def move_to(self, next_: BatchedAuditReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched audit reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'batched audit reservation'} {self.code}"

    def net_value(self) -> float:
        return round(self.threshold * float(self.starts_at), 2)

    def copy(self) -> BatchedAuditReservation:
        return BatchedAuditReservation(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            row_count=self.row_count,
            phone=self.phone,
            threshold=self.threshold,
            reviewer=self.reviewer,
            duration_minutes=self.duration_minutes,
            version=self.version,
            starts_at=self.starts_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_audit_reservation(code: str, title: str) -> BatchedAuditReservation:
    """Starts a batched audit reservation in status new."""
    return BatchedAuditReservation(
        code=code,
        title=title,
        model_id="",
        row_count=0,
        phone="",
        threshold=0.0,
        reviewer="",
        duration_minutes=0,
        version=0,
        starts_at=0,
        watermark=0,
        status=BatchedAuditReservationStatus.NEW,
    )


class BatchedAuditReservationRule(Protocol):
    """A rule a batched audit reservation must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAuditReservation) -> list[str]: ...


@dataclass
class BatchedAuditReservationThresholdRangeRule:
    min: float
    max: float

    def check(self, item: BatchedAuditReservation) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class BatchedAuditReservationRequiredCodeRule:
    message: str

    def check(self, item: BatchedAuditReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAuditReservationVersionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedAuditReservation) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class BatchedAuditReservationRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BatchedAuditReservation) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class BatchedAuditReservationValidator:
    """Runs every rule of a batched audit reservation."""

    rules: list[BatchedAuditReservationRule]

    def validate(self, item: BatchedAuditReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedAuditReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAuditReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_audit_reservation_validator() -> BatchedAuditReservationValidator:
    return BatchedAuditReservationValidator(
        rules=[BatchedAuditReservationThresholdRangeRule(min=1.0, max=533.2), BatchedAuditReservationRequiredCodeRule(message="batched audit reservation needs a value"), BatchedAuditReservationVersionRangeRule(min=80, max=255), BatchedAuditReservationRowCountRangeRule(min=16, max=3600)],
    )


class BatchedAuditReservationStore(Protocol):
    """Keeps batched audit reservations by code."""

    def find(self, code: str) -> BatchedAuditReservation | None: ...

    def save(self, item: BatchedAuditReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedAuditReservation]: ...


@dataclass
class MemoryBatchedAuditReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedAuditReservation]
    order: list[str]

    def find(self, code: str) -> BatchedAuditReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedAuditReservation) -> None:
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

    def list(self) -> list[BatchedAuditReservation]:
        out: list[BatchedAuditReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_audit_reservation_store() -> BatchedAuditReservationStore:
    return MemoryBatchedAuditReservationStore(items={}, order=[])


@dataclass
class CachedBatchedAuditReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedAuditReservationStore
    entries: dict[str, BatchedAuditReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedAuditReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedAuditReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedAuditReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedAuditReservation]:
        return self.inner.list()


def new_cached_batched_audit_reservation_store(
    inner: MemoryBatchedAuditReservationStore,
    ttl: int,
    clock: Clock,
) -> BatchedAuditReservationStore:
    return CachedBatchedAuditReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedAuditReservationQuery:
    """Selects batched audit reservations. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedAuditReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedAuditReservation]) -> list[BatchedAuditReservation]:
        matched: list[BatchedAuditReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_audit_reservations(
    store: BatchedAuditReservationStore,
    query: BatchedAuditReservationQuery,
) -> list[BatchedAuditReservation]:
    return query.apply(store.list())


class BatchedAuditReservationStep(Protocol):
    """One step of the batched audit reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedAuditReservation, value: float) -> float: ...


@dataclass
class RoundingBatchedAuditReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedAuditReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedAuditReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedAuditReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedAuditReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedAuditReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleBatchedAuditReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedAuditReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBatchedAuditReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedAuditReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedAuditReservationRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: BatchedAuditReservation, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class BatchedAuditReservationEngine:
    """Runs the batched audit reservation steps in order and keeps a trace of each."""

    steps: list[BatchedAuditReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedAuditReservation) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[BatchedAuditReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_audit_reservation_engine(flags: Registry) -> BatchedAuditReservationEngine:
    return BatchedAuditReservationEngine(
        steps=[RoundingBatchedAuditReservationAdjuster(step=1.0), CapBatchedAuditReservationAdjuster(cap=27519.0), FlaggedBatchedAuditReservationAdjuster(flags=flags, flag="batched-audit-reservation-manual", percent=1.0), TitleBatchedAuditReservationAdjuster(factors={"central": 0.82, "online": 0.88}), TieredBatchedAuditReservationAdjuster(bounds=[3749.0, 9365.0, 9439.0], rates=[0.9, 1.13, 1.05]), BatchedAuditReservationRowCountOffsetAdjuster(weight=1.5)],
        trace=[],
        floor=1.4,
        ceiling=82102.0,
    )


@dataclass
class BatchedAuditReservationView:
    """How screens and exports show a batched audit reservation."""

    code: str
    title: str
    model_id: str
    row_count_text: str
    phone: str
    threshold_text: str
    reviewer: str
    duration_minutes: str
    version: str
    starts_at: str
    watermark: str
    status_label: str


def to_batched_audit_reservation_view(item: BatchedAuditReservation) -> BatchedAuditReservationView:
    return BatchedAuditReservationView(
        code=item.code,
        title=truncate(item.title, 80),
        model_id=item.model_id,
        row_count_text=str(item.row_count),
        phone=item.phone,
        threshold_text=format(item.threshold, ".2f"),
        reviewer=item.reviewer,
        duration_minutes=str(item.duration_minutes),
        version=str(item.version),
        starts_at=str(item.starts_at),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_batched_audit_reservation_views(items: list[BatchedAuditReservation]) -> list[BatchedAuditReservationView]:
    views: list[BatchedAuditReservationView] = []
    for item in items:
        views.append(to_batched_audit_reservation_view(item))
    return views


def sum_batched_audit_reservation_view(view: BatchedAuditReservationView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_threshold = float(view.threshold_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_row_count) + parsed_threshold + float(parsed_duration_minutes)


@dataclass
class BatchedAuditReservationManager:
    """Moves batched audit reservations through their life cycle and keeps a journal of what it did."""

    store: BatchedAuditReservationStore
    validator: BatchedAuditReservationValidator
    clock: Clock
    journal: list[str]
    engine: BatchedAuditReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedAuditReservationStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedAuditReservationStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit reservation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_audit_reservation_manager(
    store: BatchedAuditReservationStore,
    clock: Clock,
    flags: Registry,
) -> BatchedAuditReservationManager:
    return BatchedAuditReservationManager(
        store=store,
        validator=default_batched_audit_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_audit_reservation_engine(flags),
    )


def normalize_batched_audit_reservation_code(code: str) -> str:
    """Puts a batched audit reservation code in its canonical BAR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BAR-"):
        return clean
    return f"BAR-{clean.replace(' ', '-')}"


def batched_audit_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55836.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55836.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_audit_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_batched_audit_reservation(score: float) -> str:
    """Names the band a batched audit reservation score falls in."""
    if score < 21.6:
        return "medium"
    if score < 82.0:
        return "watch"
    if score < 99.9:
        return "elevated"
    return "minimal"
