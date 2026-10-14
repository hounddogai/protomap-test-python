"""Regional backfill adjustments: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class RegionalBackfillAdjustmentStatus(StrEnum):
    """Where a regional backfill adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalBackfillAdjustment:
    """A regional backfill adjustment. Its code is unique within a tenant."""

    code: str
    label: str
    source: str
    pinned: bool
    floor_value: float
    channel: str
    status: RegionalBackfillAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBackfillAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalBackfillAdjustmentStatus) -> bool:
        match self.status:
            case RegionalBackfillAdjustmentStatus.IDLE:
                match next_:
                    case RegionalBackfillAdjustmentStatus.WARMING:
                        return True
                return False
            case RegionalBackfillAdjustmentStatus.WARMING:
                return next_ == RegionalBackfillAdjustmentStatus.READY or next_ == RegionalBackfillAdjustmentStatus.STOPPED
            case RegionalBackfillAdjustmentStatus.READY:
                return next_ == RegionalBackfillAdjustmentStatus.STOPPED
            case RegionalBackfillAdjustmentStatus.DRAINING:
                match next_:
                    case RegionalBackfillAdjustmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalBackfillAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional backfill adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional backfill adjustment'} {self.code}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> RegionalBackfillAdjustment:
        return RegionalBackfillAdjustment(
            code=self.code,
            label=self.label,
            source=self.source,
            pinned=self.pinned,
            floor_value=self.floor_value,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_backfill_adjustment(code: str, label: str) -> RegionalBackfillAdjustment:
    """Starts a regional backfill adjustment in status idle."""
    return RegionalBackfillAdjustment(
        code=code,
        label=label,
        source="",
        pinned=False,
        floor_value=0.0,
        channel="",
        status=RegionalBackfillAdjustmentStatus.IDLE,
    )


class RegionalBackfillAdjustmentRule(Protocol):
    """A rule a regional backfill adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalBackfillAdjustment) -> list[str]: ...


@dataclass
class RegionalBackfillAdjustmentFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RegionalBackfillAdjustment) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class RegionalBackfillAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: RegionalBackfillAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBackfillAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalBackfillAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class RegionalBackfillAdjustmentRequiredChannelRule:
    message: str

    def check(self, item: RegionalBackfillAdjustment) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBackfillAdjustmentSourceLengthRule:
    max_length: int

    def check(self, item: RegionalBackfillAdjustment) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBackfillAdjustmentChannelLengthRule:
    max_length: int

    def check(self, item: RegionalBackfillAdjustment) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBackfillAdjustmentValidator:
    """Runs every rule of a regional backfill adjustment."""

    rules: list[RegionalBackfillAdjustmentRule]

    def validate(self, item: RegionalBackfillAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalBackfillAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalBackfillAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_backfill_adjustment_validator() -> RegionalBackfillAdjustmentValidator:
    return RegionalBackfillAdjustmentValidator(
        rules=[RegionalBackfillAdjustmentFloorValueRangeRule(min=0.9, max=4773.1), RegionalBackfillAdjustmentRequiredCodeRule(message="regional backfill adjustment needs this field"), RegionalBackfillAdjustmentAllowedCodeRule(allowed=["strict"]), RegionalBackfillAdjustmentRequiredChannelRule(message="regional backfill adjustment needs an entry"), RegionalBackfillAdjustmentSourceLengthRule(max_length=32), RegionalBackfillAdjustmentChannelLengthRule(max_length=64)],
    )


class RegionalBackfillAdjustmentStore(Protocol):
    """Keeps regional backfill adjustments by code."""

    def find(self, code: str) -> RegionalBackfillAdjustment | None: ...

    def save(self, item: RegionalBackfillAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalBackfillAdjustment]: ...


@dataclass
class MemoryRegionalBackfillAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalBackfillAdjustment]
    order: list[str]

    def find(self, code: str) -> RegionalBackfillAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalBackfillAdjustment) -> None:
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

    def list(self) -> list[RegionalBackfillAdjustment]:
        out: list[RegionalBackfillAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_backfill_adjustment_store() -> RegionalBackfillAdjustmentStore:
    return MemoryRegionalBackfillAdjustmentStore(items={}, order=[])


@dataclass
class CachedRegionalBackfillAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalBackfillAdjustmentStore
    entries: dict[str, RegionalBackfillAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalBackfillAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalBackfillAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalBackfillAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalBackfillAdjustment]:
        return self.inner.list()


def new_cached_regional_backfill_adjustment_store(
    inner: MemoryRegionalBackfillAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalBackfillAdjustmentStore:
    return CachedRegionalBackfillAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalBackfillAdjustmentQuery:
    """Selects regional backfill adjustments. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalBackfillAdjustment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalBackfillAdjustment]) -> list[RegionalBackfillAdjustment]:
        matched: list[RegionalBackfillAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_backfill_adjustments(
    store: RegionalBackfillAdjustmentStore,
    query: RegionalBackfillAdjustmentQuery,
) -> list[RegionalBackfillAdjustment]:
    return query.apply(store.list())


@dataclass
class RegionalBackfillAdjustmentService:
    """Moves regional backfill adjustments through their life cycle and keeps a journal of what it did."""

    store: RegionalBackfillAdjustmentStore
    validator: RegionalBackfillAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional backfill adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalBackfillAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional backfill adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalBackfillAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_regional_backfill_adjustment_service(
    store: RegionalBackfillAdjustmentStore,
    clock: Clock,
) -> RegionalBackfillAdjustmentService:
    return RegionalBackfillAdjustmentService(
        store=store,
        validator=default_regional_backfill_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def normalize_regional_backfill_adjustment_code(code: str) -> str:
    """Puts a regional backfill adjustment code in its canonical RBA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RBA-"):
        return clean
    return f"RBA-{clean.replace(' ', '-')}"


def classify_regional_backfill_adjustment(score: float) -> str:
    """Names the band a regional backfill adjustment score falls in."""
    if score < 33.8:
        return "elevated"
    if score < 95.4:
        return "medium"
    return "high"
