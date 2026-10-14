"""Tiered snapshot segments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class TieredSnapshotSegmentStatus(StrEnum):
    """Where a tiered snapshot segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredSnapshotSegment:
    """A tiered snapshot segment as the snapshot team keeps it."""

    code: str
    title: str
    pinned: bool
    attempts: int
    owner_team: str
    model_id: str
    status: TieredSnapshotSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSnapshotSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredSnapshotSegmentStatus) -> bool:
        match self.status:
            case TieredSnapshotSegmentStatus.PROPOSED:
                match next_:
                    case TieredSnapshotSegmentStatus.WITHDRAWN:
                        return True
                return False
            case TieredSnapshotSegmentStatus.APPROVED:
                match next_:
                    case TieredSnapshotSegmentStatus.REJECTED:
                        return True
                return False
            case TieredSnapshotSegmentStatus.REJECTED:
                match next_:
                    case TieredSnapshotSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TieredSnapshotSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered snapshot segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> TieredSnapshotSegment:
        return TieredSnapshotSegment(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            attempts=self.attempts,
            owner_team=self.owner_team,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_snapshot_segment(code: str, title: str) -> TieredSnapshotSegment:
    """Starts a tiered snapshot segment in status proposed."""
    return TieredSnapshotSegment(
        code=code,
        title=title,
        pinned=False,
        attempts=0,
        owner_team="",
        model_id="",
        status=TieredSnapshotSegmentStatus.PROPOSED,
    )


class TieredSnapshotSegmentRule(Protocol):
    """A rule a tiered snapshot segment must pass. Check returns its problems, or none."""

    def check(self, item: TieredSnapshotSegment) -> list[str]: ...


@dataclass
class TieredSnapshotSegmentRequiredCodeRule:
    message: str

    def check(self, item: TieredSnapshotSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSnapshotSegmentRequiredModelIdRule:
    message: str

    def check(self, item: TieredSnapshotSegment) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSnapshotSegmentPinnedGuardRule:
    limit: int

    def check(self, item: TieredSnapshotSegment) -> list[str]:
        if item.pinned and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while pinned"]
        return []


@dataclass
class TieredSnapshotSegmentAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TieredSnapshotSegment) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSnapshotSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredSnapshotSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class TieredSnapshotSegmentOwnerTeamLengthRule:
    max_length: int

    def check(self, item: TieredSnapshotSegment) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSnapshotSegmentValidator:
    """Runs every rule of a tiered snapshot segment."""

    rules: list[TieredSnapshotSegmentRule]

    def validate(self, item: TieredSnapshotSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredSnapshotSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSnapshotSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_snapshot_segment_validator() -> TieredSnapshotSegmentValidator:
    return TieredSnapshotSegmentValidator(
        rules=[TieredSnapshotSegmentRequiredCodeRule(message="tiered snapshot segment needs this field"), TieredSnapshotSegmentRequiredModelIdRule(message="tiered snapshot segment needs this field"), TieredSnapshotSegmentPinnedGuardRule(limit=120), TieredSnapshotSegmentAttemptsRangeRule(min=120, max=86400), TieredSnapshotSegmentAllowedCodeRule(allowed=["capped", "legacy"]), TieredSnapshotSegmentOwnerTeamLengthRule(max_length=3600)],
    )


class TieredSnapshotSegmentStore(Protocol):
    """Keeps tiered snapshot segments by code."""

    def find(self, code: str) -> TieredSnapshotSegment | None: ...

    def save(self, item: TieredSnapshotSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSnapshotSegment]: ...


@dataclass
class MemoryTieredSnapshotSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSnapshotSegment]
    order: list[str]

    def find(self, code: str) -> TieredSnapshotSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSnapshotSegment) -> None:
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

    def list(self) -> list[TieredSnapshotSegment]:
        out: list[TieredSnapshotSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_snapshot_segment_store() -> TieredSnapshotSegmentStore:
    return MemoryTieredSnapshotSegmentStore(items={}, order=[])


@dataclass
class CachedTieredSnapshotSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSnapshotSegmentStore
    entries: dict[str, TieredSnapshotSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSnapshotSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSnapshotSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSnapshotSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSnapshotSegment]:
        return self.inner.list()


def new_cached_tiered_snapshot_segment_store(
    inner: MemoryTieredSnapshotSegmentStore,
    ttl: int,
    clock: Clock,
) -> TieredSnapshotSegmentStore:
    return CachedTieredSnapshotSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredSnapshotSegmentQuery:
    """Selects tiered snapshot segments. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSnapshotSegment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSnapshotSegment]) -> list[TieredSnapshotSegment]:
        matched: list[TieredSnapshotSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_snapshot_segments(
    store: TieredSnapshotSegmentStore,
    query: TieredSnapshotSegmentQuery,
) -> list[TieredSnapshotSegment]:
    return query.apply(store.list())


class TieredSnapshotSegmentFactor(Protocol):
    """One step of the tiered snapshot segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredSnapshotSegment, value: float) -> float: ...


@dataclass
class RoundingTieredSnapshotSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredSnapshotSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredSnapshotSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredSnapshotSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamTieredSnapshotSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredSnapshotSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTieredSnapshotSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredSnapshotSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSnapshotSegmentEngine:
    """Runs the tiered snapshot segment steps in order and keeps a trace of each."""

    steps: list[TieredSnapshotSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredSnapshotSegment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredSnapshotSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_snapshot_segment_engine(flags: Registry) -> TieredSnapshotSegmentEngine:
    return TieredSnapshotSegmentEngine(
        steps=[RoundingTieredSnapshotSegmentAdjuster(step=0.1), FlaggedTieredSnapshotSegmentAdjuster(flags=flags, flag="tiered-snapshot-segment-capped", percent=-4.1), OwnerTeamTieredSnapshotSegmentAdjuster(factors={"north": 1.31}), CapTieredSnapshotSegmentAdjuster(cap=18412.0)],
        trace=[],
        floor=2.4,
        ceiling=71103.1,
    )


@dataclass
class TieredSnapshotSegmentService:
    """Moves tiered snapshot segments through their life cycle and keeps a journal of what it did."""

    store: TieredSnapshotSegmentStore
    validator: TieredSnapshotSegmentValidator
    clock: Clock
    journal: list[str]
    engine: TieredSnapshotSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered snapshot segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredSnapshotSegmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered snapshot segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredSnapshotSegmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered snapshot segment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_tiered_snapshot_segment_service(
    store: TieredSnapshotSegmentStore,
    clock: Clock,
    flags: Registry,
) -> TieredSnapshotSegmentService:
    return TieredSnapshotSegmentService(
        store=store,
        validator=default_tiered_snapshot_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_snapshot_segment_engine(flags),
    )


def tiered_snapshot_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def tiered_snapshot_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
