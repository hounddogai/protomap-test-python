"""Snapshot records: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class SnapshotRecordStatus(StrEnum):
    """Where a snapshot record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SnapshotRecord:
    """The record of a snapshot record and its current status."""

    code: str
    label: str
    ends_at: int
    contact_email: str
    feature_name: str
    owner_id: str
    duration_minutes: int
    approved: bool
    discount: float
    reviewer: str
    timezone: str
    status: SnapshotRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SnapshotRecordStatus) -> bool:
        match self.status:
            case SnapshotRecordStatus.IDLE:
                return next_ == SnapshotRecordStatus.READY or next_ == SnapshotRecordStatus.DRAINING
            case SnapshotRecordStatus.WARMING:
                match next_:
                    case SnapshotRecordStatus.READY:
                        return True
                return False
            case SnapshotRecordStatus.READY:
                return next_ == SnapshotRecordStatus.DRAINING or next_ == SnapshotRecordStatus.STOPPED
            case SnapshotRecordStatus.DRAINING:
                match next_:
                    case SnapshotRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'snapshot record'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.duration_minutes) + float(self.ends_at), 2)

    def copy(self) -> SnapshotRecord:
        return SnapshotRecord(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            contact_email=self.contact_email,
            feature_name=self.feature_name,
            owner_id=self.owner_id,
            duration_minutes=self.duration_minutes,
            approved=self.approved,
            discount=self.discount,
            reviewer=self.reviewer,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_snapshot_record(code: str, label: str) -> SnapshotRecord:
    """Starts a snapshot record in status idle."""
    return SnapshotRecord(
        code=code,
        label=label,
        ends_at=0,
        contact_email="",
        feature_name="",
        owner_id="",
        duration_minutes=0,
        approved=False,
        discount=0.0,
        reviewer="",
        timezone="",
        status=SnapshotRecordStatus.IDLE,
    )


class SnapshotRecordRule(Protocol):
    """A rule a snapshot record must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotRecord) -> list[str]: ...


@dataclass
class SnapshotRecordRequiredContactEmailRule:
    message: str

    def check(self, item: SnapshotRecord) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotRecordCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotRecordDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotRecord) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class SnapshotRecordFeatureNameLengthRule:
    max_length: int

    def check(self, item: SnapshotRecord) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotRecordEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotRecord) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class SnapshotRecordAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: SnapshotRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is duplicated"]
        return []


@dataclass
class SnapshotRecordValidator:
    """Runs every rule of a snapshot record."""

    rules: list[SnapshotRecordRule]

    def validate(self, item: SnapshotRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_record_validator() -> SnapshotRecordValidator:
    return SnapshotRecordValidator(
        rules=[SnapshotRecordRequiredContactEmailRule(message="snapshot record needs a value"), SnapshotRecordCodePrefixRule(prefix="OPS"), SnapshotRecordDurationMinutesRangeRule(min=3600, max=86400), SnapshotRecordFeatureNameLengthRule(max_length=86400), SnapshotRecordEndsAtRangeRule(min=32, max=64), SnapshotRecordAllowedReviewerRule(allowed=["pending", "regional"])],
    )


class SnapshotRecordStore(Protocol):
    """Keeps snapshot records by code."""

    def find(self, code: str) -> SnapshotRecord | None: ...

    def save(self, item: SnapshotRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotRecord]: ...


@dataclass
class MemorySnapshotRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotRecord]
    order: list[str]

    def find(self, code: str) -> SnapshotRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotRecord) -> None:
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

    def list(self) -> list[SnapshotRecord]:
        out: list[SnapshotRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_record_store() -> SnapshotRecordStore:
    return MemorySnapshotRecordStore(items={}, order=[])


@dataclass
class CachedSnapshotRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotRecordStore
    entries: dict[str, SnapshotRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotRecord]:
        return self.inner.list()


def new_cached_snapshot_record_store(
    inner: MemorySnapshotRecordStore,
    ttl: int,
    clock: Clock,
) -> SnapshotRecordStore:
    return CachedSnapshotRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotRecordQuery:
    """Selects snapshot records. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotRecord]) -> list[SnapshotRecord]:
        matched: list[SnapshotRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_records(store: SnapshotRecordStore, query: SnapshotRecordQuery) -> list[SnapshotRecord]:
    return query.apply(store.list())


class SnapshotRecordFactor(Protocol):
    """One step of the snapshot record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotRecord, value: float) -> float: ...


@dataclass
class FlaggedSnapshotRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSnapshotRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelSnapshotRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SnapshotRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSnapshotRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSnapshotRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SnapshotRecordEngine:
    """Runs the snapshot record steps in order and keeps a trace of each."""

    steps: list[SnapshotRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SnapshotRecord) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_snapshot_record_engine(flags: Registry) -> SnapshotRecordEngine:
    return SnapshotRecordEngine(
        steps=[FlaggedSnapshotRecordAdjuster(flags=flags, flag="snapshot-record-fallback", percent=4.8), PercentSnapshotRecordAdjuster(percent=-7.2), LabelSnapshotRecordAdjuster(factors={"east": 0.76}), MinimumSnapshotRecordAdjuster(minimum=6.8), RoundingSnapshotRecordAdjuster(step=0.1)],
        trace=[],
        floor=2.4,
        ceiling=23334.9,
    )


@dataclass
class SnapshotRecordService:
    """Moves snapshot records through their life cycle and keeps a journal of what it did."""

    store: SnapshotRecordStore
    validator: SnapshotRecordValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot record {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot record {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_snapshot_record_service(store: SnapshotRecordStore, clock: Clock, flags: Registry) -> SnapshotRecordService:
    return SnapshotRecordService(
        store=store,
        validator=default_snapshot_record_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_record_engine(flags),
    )


def snapshot_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_snapshot_record_code(code: str) -> str:
    """Puts a snapshot record code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"


def classify_snapshot_record(score: float) -> str:
    """Names the band a snapshot record score falls in."""
    if score < 23.5:
        return "low"
    if score < 46.7:
        return "high"
    return "medium"


def snapshot_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
