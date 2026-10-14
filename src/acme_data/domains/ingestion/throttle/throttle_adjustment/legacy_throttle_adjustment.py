"""Legacy throttle adjustments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class LegacyThrottleAdjustmentStatus(StrEnum):
    """Where a legacy throttle adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyThrottleAdjustment:
    """A legacy throttle adjustment as the throttle team keeps it."""

    code: str
    title: str
    revision: int
    ends_at: int
    limit: int
    owner_team: str
    archived: bool
    null_ratio: float
    pinned: bool
    external_ref: str
    version: int
    status: LegacyThrottleAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyThrottleAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyThrottleAdjustmentStatus) -> bool:
        match self.status:
            case LegacyThrottleAdjustmentStatus.IDLE:
                return next_ == LegacyThrottleAdjustmentStatus.READY
            case LegacyThrottleAdjustmentStatus.WARMING:
                return next_ == LegacyThrottleAdjustmentStatus.STOPPED
            case LegacyThrottleAdjustmentStatus.READY:
                match next_:
                    case LegacyThrottleAdjustmentStatus.DRAINING:
                        return True
                return False
            case LegacyThrottleAdjustmentStatus.DRAINING:
                match next_:
                    case LegacyThrottleAdjustmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyThrottleAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy throttle adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(float(self.revision) - self.null_ratio, 2)

    def copy(self) -> LegacyThrottleAdjustment:
        return LegacyThrottleAdjustment(
            code=self.code,
            title=self.title,
            revision=self.revision,
            ends_at=self.ends_at,
            limit=self.limit,
            owner_team=self.owner_team,
            archived=self.archived,
            null_ratio=self.null_ratio,
            pinned=self.pinned,
            external_ref=self.external_ref,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_throttle_adjustment(code: str, title: str) -> LegacyThrottleAdjustment:
    """Starts a legacy throttle adjustment in status idle."""
    return LegacyThrottleAdjustment(
        code=code,
        title=title,
        revision=0,
        ends_at=0,
        limit=0,
        owner_team="",
        archived=False,
        null_ratio=0.0,
        pinned=False,
        external_ref="",
        version=0,
        status=LegacyThrottleAdjustmentStatus.IDLE,
    )


class LegacyThrottleAdjustmentRule(Protocol):
    """A rule a legacy throttle adjustment must pass. Check returns its problems, or none."""

    def check(self, item: LegacyThrottleAdjustment) -> list[str]: ...


@dataclass
class LegacyThrottleAdjustmentAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: LegacyThrottleAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is stale"]
        return []


@dataclass
class LegacyThrottleAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: LegacyThrottleAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyThrottleAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: LegacyThrottleAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyThrottleAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: LegacyThrottleAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyThrottleAdjustmentValidator:
    """Runs every rule of a legacy throttle adjustment."""

    rules: list[LegacyThrottleAdjustmentRule]

    def validate(self, item: LegacyThrottleAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyThrottleAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyThrottleAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_throttle_adjustment_validator() -> LegacyThrottleAdjustmentValidator:
    return LegacyThrottleAdjustmentValidator(
        rules=[LegacyThrottleAdjustmentAllowedExternalRefRule(allowed=["fallback", "tiered", "strict"]), LegacyThrottleAdjustmentTitleLengthRule(max_length=80), LegacyThrottleAdjustmentCodePrefixRule(prefix="X"), LegacyThrottleAdjustmentRequiredCodeRule(message="legacy throttle adjustment needs this field")],
    )


class LegacyThrottleAdjustmentStore(Protocol):
    """Keeps legacy throttle adjustments by code."""

    def find(self, code: str) -> LegacyThrottleAdjustment | None: ...

    def save(self, item: LegacyThrottleAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyThrottleAdjustment]: ...


@dataclass
class MemoryLegacyThrottleAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyThrottleAdjustment]
    order: list[str]

    def find(self, code: str) -> LegacyThrottleAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyThrottleAdjustment) -> None:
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

    def list(self) -> list[LegacyThrottleAdjustment]:
        out: list[LegacyThrottleAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_throttle_adjustment_store() -> LegacyThrottleAdjustmentStore:
    return MemoryLegacyThrottleAdjustmentStore(items={}, order=[])


@dataclass
class CachedLegacyThrottleAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyThrottleAdjustmentStore
    entries: dict[str, LegacyThrottleAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyThrottleAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyThrottleAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyThrottleAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyThrottleAdjustment]:
        return self.inner.list()


def new_cached_legacy_throttle_adjustment_store(
    inner: MemoryLegacyThrottleAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> LegacyThrottleAdjustmentStore:
    return CachedLegacyThrottleAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyThrottleAdjustmentQuery:
    """Selects legacy throttle adjustments. Empty fields match all."""

    owner_team: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyThrottleAdjustment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyThrottleAdjustment]) -> list[LegacyThrottleAdjustment]:
        matched: list[LegacyThrottleAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_throttle_adjustments(
    store: LegacyThrottleAdjustmentStore,
    query: LegacyThrottleAdjustmentQuery,
) -> list[LegacyThrottleAdjustment]:
    return query.apply(store.list())


class LegacyThrottleAdjustmentModifier(Protocol):
    """One step of the legacy throttle adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyThrottleAdjustment, value: float) -> float: ...


@dataclass
class OwnerTeamLegacyThrottleAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: LegacyThrottleAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLegacyThrottleAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyThrottleAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLegacyThrottleAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyThrottleAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyThrottleAdjustmentEngine:
    """Runs the legacy throttle adjustment steps in order and keeps a trace of each."""

    steps: list[LegacyThrottleAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyThrottleAdjustment) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[LegacyThrottleAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_throttle_adjustment_engine() -> LegacyThrottleAdjustmentEngine:
    return LegacyThrottleAdjustmentEngine(
        steps=[OwnerTeamLegacyThrottleAdjustmentAdjuster(factors={"north": 1.27, "south": 1.31, "east": 0.84}), MinimumLegacyThrottleAdjustmentAdjuster(minimum=25.0), CapLegacyThrottleAdjustmentAdjuster(cap=49472.0)],
        trace=[],
        floor=1.0,
        ceiling=85678.6,
    )


@dataclass
class LegacyThrottleAdjustmentService:
    """Moves legacy throttle adjustments through their life cycle and keeps a journal of what it did."""

    store: LegacyThrottleAdjustmentStore
    validator: LegacyThrottleAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: LegacyThrottleAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy throttle adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyThrottleAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy throttle adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyThrottleAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy throttle adjustment {code} not found")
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


def new_legacy_throttle_adjustment_service(
    store: LegacyThrottleAdjustmentStore,
    clock: Clock,
) -> LegacyThrottleAdjustmentService:
    return LegacyThrottleAdjustmentService(
        store=store,
        validator=default_legacy_throttle_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_throttle_adjustment_engine(),
    )


def legacy_throttle_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80780.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80780.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_throttle_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_throttle_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
