"""Legacy quarantine slots: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LegacyQuarantineSlotStatus(StrEnum):
    """Where a legacy quarantine slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyQuarantineSlot:
    """A legacy quarantine slot as the quarantine team keeps it."""

    code: str
    name: str
    reviewer: str
    priority: int
    active: bool
    duration_minutes: int
    contact_email: str
    schema_version: int
    status: LegacyQuarantineSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQuarantineSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyQuarantineSlotStatus) -> bool:
        match self.status:
            case LegacyQuarantineSlotStatus.PROPOSED:
                return next_ == LegacyQuarantineSlotStatus.WITHDRAWN
            case LegacyQuarantineSlotStatus.APPROVED:
                match next_:
                    case LegacyQuarantineSlotStatus.REJECTED | LegacyQuarantineSlotStatus.WITHDRAWN:
                        return True
                return False
            case LegacyQuarantineSlotStatus.REJECTED:
                match next_:
                    case LegacyQuarantineSlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyQuarantineSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy quarantine slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(float(self.duration_minutes) * float(self.priority), 2)

    def copy(self) -> LegacyQuarantineSlot:
        return LegacyQuarantineSlot(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            priority=self.priority,
            active=self.active,
            duration_minutes=self.duration_minutes,
            contact_email=self.contact_email,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_quarantine_slot(code: str, name: str) -> LegacyQuarantineSlot:
    """Starts a legacy quarantine slot in status proposed."""
    return LegacyQuarantineSlot(
        code=code,
        name=name,
        reviewer="",
        priority=0,
        active=False,
        duration_minutes=0,
        contact_email="",
        schema_version=0,
        status=LegacyQuarantineSlotStatus.PROPOSED,
    )


class LegacyQuarantineSlotRule(Protocol):
    """A rule a legacy quarantine slot must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQuarantineSlot) -> list[str]: ...


@dataclass
class LegacyQuarantineSlotCodeLengthRule:
    max_length: int

    def check(self, item: LegacyQuarantineSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQuarantineSlotRequiredNameRule:
    message: str

    def check(self, item: LegacyQuarantineSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQuarantineSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyQuarantineSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class LegacyQuarantineSlotActiveGuardRule:
    limit: int

    def check(self, item: LegacyQuarantineSlot) -> list[str]:
        if item.active and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while active"]
        return []


@dataclass
class LegacyQuarantineSlotReviewerLengthRule:
    max_length: int

    def check(self, item: LegacyQuarantineSlot) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQuarantineSlotPriorityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQuarantineSlot) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class LegacyQuarantineSlotValidator:
    """Runs every rule of a legacy quarantine slot."""

    rules: list[LegacyQuarantineSlotRule]

    def validate(self, item: LegacyQuarantineSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyQuarantineSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQuarantineSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_quarantine_slot_validator() -> LegacyQuarantineSlotValidator:
    return LegacyQuarantineSlotValidator(
        rules=[LegacyQuarantineSlotCodeLengthRule(max_length=1000), LegacyQuarantineSlotRequiredNameRule(message="legacy quarantine slot needs this field"), LegacyQuarantineSlotAllowedCodeRule(allowed=[]), LegacyQuarantineSlotActiveGuardRule(limit=1000), LegacyQuarantineSlotReviewerLengthRule(max_length=120), LegacyQuarantineSlotPriorityRangeRule(min=16, max=3600)],
    )


class LegacyQuarantineSlotStore(Protocol):
    """Keeps legacy quarantine slots by code."""

    def find(self, code: str) -> LegacyQuarantineSlot | None: ...

    def save(self, item: LegacyQuarantineSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQuarantineSlot]: ...


@dataclass
class MemoryLegacyQuarantineSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQuarantineSlot]
    order: list[str]

    def find(self, code: str) -> LegacyQuarantineSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQuarantineSlot) -> None:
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

    def list(self) -> list[LegacyQuarantineSlot]:
        out: list[LegacyQuarantineSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_quarantine_slot_store() -> LegacyQuarantineSlotStore:
    return MemoryLegacyQuarantineSlotStore(items={}, order=[])


@dataclass
class CachedLegacyQuarantineSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQuarantineSlotStore
    entries: dict[str, LegacyQuarantineSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQuarantineSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQuarantineSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQuarantineSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQuarantineSlot]:
        return self.inner.list()


def new_cached_legacy_quarantine_slot_store(
    inner: MemoryLegacyQuarantineSlotStore,
    ttl: int,
    clock: Clock,
) -> LegacyQuarantineSlotStore:
    return CachedLegacyQuarantineSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQuarantineSlotQuery:
    """Selects legacy quarantine slots. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQuarantineSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQuarantineSlot]) -> list[LegacyQuarantineSlot]:
        matched: list[LegacyQuarantineSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_quarantine_slots(
    store: LegacyQuarantineSlotStore,
    query: LegacyQuarantineSlotQuery,
) -> list[LegacyQuarantineSlot]:
    return query.apply(store.list())


class LegacyQuarantineSlotModifier(Protocol):
    """One step of the legacy quarantine slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyQuarantineSlot, value: float) -> float: ...


@dataclass
class NameLegacyQuarantineSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyQuarantineSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyQuarantineSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyQuarantineSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacyQuarantineSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyQuarantineSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLegacyQuarantineSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyQuarantineSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyQuarantineSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyQuarantineSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyQuarantineSlotEngine:
    """Runs the legacy quarantine slot steps in order and keeps a trace of each."""

    steps: list[LegacyQuarantineSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyQuarantineSlot) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyQuarantineSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_quarantine_slot_engine(flags: Registry) -> LegacyQuarantineSlotEngine:
    return LegacyQuarantineSlotEngine(
        steps=[NameLegacyQuarantineSlotAdjuster(factors={"west": 1.31}), RoundingLegacyQuarantineSlotAdjuster(step=0.25), FlaggedLegacyQuarantineSlotAdjuster(flags=flags, flag="legacy-quarantine-slot-scheduled", percent=-0.3), PercentLegacyQuarantineSlotAdjuster(percent=-15.3), CapLegacyQuarantineSlotAdjuster(cap=10970.0)],
        trace=[],
        floor=2.1,
        ceiling=86141.5,
    )


def legacy_quarantine_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def legacy_quarantine_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_quarantine_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88284.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88284.0:
            break
        spent += amount
        accepted += 1
    return accepted
