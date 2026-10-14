"""Capped consent slots: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedConsentSlotStatus(StrEnum):
    """Where a capped consent slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedConsentSlot:
    """A capped consent slot as the consent team keeps it."""

    code: str
    name: str
    pinned: bool
    column: str
    ends_at: int
    status: CappedConsentSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedConsentSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedConsentSlotStatus) -> bool:
        match self.status:
            case CappedConsentSlotStatus.IDLE:
                return next_ == CappedConsentSlotStatus.DRAINING
            case CappedConsentSlotStatus.WARMING:
                return next_ == CappedConsentSlotStatus.READY or next_ == CappedConsentSlotStatus.STOPPED
            case CappedConsentSlotStatus.READY:
                return next_ == CappedConsentSlotStatus.DRAINING or next_ == CappedConsentSlotStatus.STOPPED
            case CappedConsentSlotStatus.DRAINING:
                return next_ == CappedConsentSlotStatus.STOPPED
        return False

    def move_to(self, next_: CappedConsentSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped consent slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> CappedConsentSlot:
        return CappedConsentSlot(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            column=self.column,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_consent_slot(code: str, name: str) -> CappedConsentSlot:
    """Starts a capped consent slot in status idle."""
    return CappedConsentSlot(
        code=code,
        name=name,
        pinned=False,
        column="",
        ends_at=0,
        status=CappedConsentSlotStatus.IDLE,
    )


class CappedConsentSlotRule(Protocol):
    """A rule a capped consent slot must pass. Check returns its problems, or none."""

    def check(self, item: CappedConsentSlot) -> list[str]: ...


@dataclass
class CappedConsentSlotCodePrefixRule:
    prefix: str

    def check(self, item: CappedConsentSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedConsentSlotEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedConsentSlot) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class CappedConsentSlotRequiredCodeRule:
    message: str

    def check(self, item: CappedConsentSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConsentSlotPinnedGuardRule:
    limit: int

    def check(self, item: CappedConsentSlot) -> list[str]:
        if item.pinned and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CappedConsentSlotValidator:
    """Runs every rule of a capped consent slot."""

    rules: list[CappedConsentSlotRule]

    def validate(self, item: CappedConsentSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedConsentSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedConsentSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_consent_slot_validator() -> CappedConsentSlotValidator:
    return CappedConsentSlotValidator(
        rules=[CappedConsentSlotCodePrefixRule(prefix="Q"), CappedConsentSlotEndsAtRangeRule(min=16, max=86400), CappedConsentSlotRequiredCodeRule(message="capped consent slot needs this field"), CappedConsentSlotPinnedGuardRule(limit=3600)],
    )


class CappedConsentSlotStore(Protocol):
    """Keeps capped consent slots by code."""

    def find(self, code: str) -> CappedConsentSlot | None: ...

    def save(self, item: CappedConsentSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedConsentSlot]: ...


@dataclass
class MemoryCappedConsentSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedConsentSlot]
    order: list[str]

    def find(self, code: str) -> CappedConsentSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedConsentSlot) -> None:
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

    def list(self) -> list[CappedConsentSlot]:
        out: list[CappedConsentSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_consent_slot_store() -> CappedConsentSlotStore:
    return MemoryCappedConsentSlotStore(items={}, order=[])


@dataclass
class CachedCappedConsentSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedConsentSlotStore
    entries: dict[str, CappedConsentSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedConsentSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedConsentSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedConsentSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedConsentSlot]:
        return self.inner.list()


def new_cached_capped_consent_slot_store(
    inner: MemoryCappedConsentSlotStore,
    ttl: int,
    clock: Clock,
) -> CappedConsentSlotStore:
    return CachedCappedConsentSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedConsentSlotQuery:
    """Selects capped consent slots. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedConsentSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedConsentSlot]) -> list[CappedConsentSlot]:
        matched: list[CappedConsentSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_consent_slots(
    store: CappedConsentSlotStore,
    query: CappedConsentSlotQuery,
) -> list[CappedConsentSlot]:
    return query.apply(store.list())


class CappedConsentSlotStep(Protocol):
    """One step of the capped consent slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedConsentSlot, value: float) -> float: ...


@dataclass
class RoundingCappedConsentSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedConsentSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedConsentSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedConsentSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedConsentSlotEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: CappedConsentSlot, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class NameCappedConsentSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedConsentSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedConsentSlotEngine:
    """Runs the capped consent slot steps in order and keeps a trace of each."""

    steps: list[CappedConsentSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedConsentSlot) -> float:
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

    def evaluate_all(self, items: list[CappedConsentSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_consent_slot_engine(flags: Registry) -> CappedConsentSlotEngine:
    return CappedConsentSlotEngine(
        steps=[RoundingCappedConsentSlotAdjuster(step=5.0), FlaggedCappedConsentSlotAdjuster(flags=flags, flag="capped-consent-slot-legacy", percent=5.2), CappedConsentSlotEndsAtOffsetAdjuster(weight=1.54), NameCappedConsentSlotAdjuster(factors={"north": 1.25})],
        trace=[],
        floor=3.0,
        ceiling=63828.4,
    )


@dataclass
class CappedConsentSlotView:
    """How screens and exports show a capped consent slot."""

    code: str
    name_text: str
    pinned_text: str
    column_text: str
    ends_at_text: str
    status_label: str


def to_capped_consent_slot_view(item: CappedConsentSlot) -> CappedConsentSlotView:
    return CappedConsentSlotView(
        code=item.code,
        name_text=item.name,
        pinned_text=f"{item.pinned}",
        column_text=item.column,
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_capped_consent_slot_views(items: list[CappedConsentSlot]) -> list[CappedConsentSlotView]:
    views: list[CappedConsentSlotView] = []
    for item in items:
        views.append(to_capped_consent_slot_view(item))
    return views


def sum_capped_consent_slot_view(view: CappedConsentSlotView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_ends_at)


def probe_capped_consent_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-consent-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_consent_slot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def capped_consent_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87503.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87503.0:
            break
        spent += amount
        accepted += 1
    return accepted
