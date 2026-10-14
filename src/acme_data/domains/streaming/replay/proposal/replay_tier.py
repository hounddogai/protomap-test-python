"""Replay tiers: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ReplayTierStatus(StrEnum):
    """Where a replay tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ReplayTier:
    """A replay tier. Its code is unique within a tenant."""

    code: str
    name: str
    created_at: int
    job_id: str
    timezone: str
    status: ReplayTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ReplayTierStatus) -> bool:
        match self.status:
            case ReplayTierStatus.CREATED:
                match next_:
                    case ReplayTierStatus.VALIDATED:
                        return True
                return False
            case ReplayTierStatus.VALIDATED:
                return next_ == ReplayTierStatus.PUBLISHED or next_ == ReplayTierStatus.RETIRED
            case ReplayTierStatus.PUBLISHED:
                match next_:
                    case ReplayTierStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> ReplayTier:
        return ReplayTier(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            job_id=self.job_id,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_replay_tier(code: str, name: str) -> ReplayTier:
    """Starts a replay tier in status created."""
    return ReplayTier(code=code, name=name, created_at=0, job_id="", timezone="", status=ReplayTierStatus.CREATED)


class ReplayTierRule(Protocol):
    """A rule a replay tier must pass. Check returns its problems, or none."""

    def check(self, item: ReplayTier) -> list[str]: ...


@dataclass
class ReplayTierCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ReplayTier) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ReplayTierRequiredCodeRule:
    message: str

    def check(self, item: ReplayTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayTierCodeLengthRule:
    max_length: int

    def check(self, item: ReplayTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayTierRequiredTimezoneRule:
    message: str

    def check(self, item: ReplayTier) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayTierRequiredNameRule:
    message: str

    def check(self, item: ReplayTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayTierValidator:
    """Runs every rule of a replay tier."""

    rules: list[ReplayTierRule]

    def validate(self, item: ReplayTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_tier_validator() -> ReplayTierValidator:
    return ReplayTierValidator(
        rules=[ReplayTierCreatedAtRangeRule(min=16, max=86400), ReplayTierRequiredCodeRule(message="replay tier needs an entry"), ReplayTierCodeLengthRule(max_length=1000), ReplayTierRequiredTimezoneRule(message="replay tier needs this field"), ReplayTierRequiredNameRule(message="replay tier needs an entry")],
    )


class ReplayTierStore(Protocol):
    """Keeps replay tiers by code."""

    def find(self, code: str) -> ReplayTier | None: ...

    def save(self, item: ReplayTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayTier]: ...


@dataclass
class MemoryReplayTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayTier]
    order: list[str]

    def find(self, code: str) -> ReplayTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayTier) -> None:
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

    def list(self) -> list[ReplayTier]:
        out: list[ReplayTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_tier_store() -> ReplayTierStore:
    return MemoryReplayTierStore(items={}, order=[])


@dataclass
class CachedReplayTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayTierStore
    entries: dict[str, ReplayTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayTier]:
        return self.inner.list()


def new_cached_replay_tier_store(inner: MemoryReplayTierStore, ttl: int, clock: Clock) -> ReplayTierStore:
    return CachedReplayTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayTierQuery:
    """Selects replay tiers. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayTier]) -> list[ReplayTier]:
        matched: list[ReplayTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_tiers(store: ReplayTierStore, query: ReplayTierQuery) -> list[ReplayTier]:
    return query.apply(store.list())


class ReplayTierFactor(Protocol):
    """One step of the replay tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayTier, value: float) -> float: ...


@dataclass
class RoundingReplayTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ReplayTierCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ReplayTier, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class NameReplayTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ReplayTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapReplayTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumReplayTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedReplayTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayTierEngine:
    """Runs the replay tier steps in order and keeps a trace of each."""

    steps: list[ReplayTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ReplayTier) -> float:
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

    def evaluate_all(self, items: list[ReplayTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_replay_tier_engine(flags: Registry) -> ReplayTierEngine:
    return ReplayTierEngine(
        steps=[RoundingReplayTierAdjuster(step=0.25), ReplayTierCreatedAtOffsetAdjuster(weight=1.77), NameReplayTierAdjuster(factors={"retail": 1.03, "central": 0.82, "west": 1.36}), CapReplayTierAdjuster(cap=41255.0), MinimumReplayTierAdjuster(minimum=6.6), FlaggedReplayTierAdjuster(flags=flags, flag="replay-tier-tiered", percent=-3.6)],
        trace=[],
        floor=1.6,
        ceiling=33739.2,
    )


@dataclass
class ReplayTierWorkflow:
    """Moves replay tiers through their life cycle and keeps a journal of what it did."""

    store: ReplayTierStore
    validator: ReplayTierValidator
    clock: Clock
    journal: list[str]
    engine: ReplayTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayTierStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayTierStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay tier {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_replay_tier_workflow(store: ReplayTierStore, clock: Clock, flags: Registry) -> ReplayTierWorkflow:
    return ReplayTierWorkflow(
        store=store,
        validator=default_replay_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_tier_engine(flags),
    )


def normalize_replay_tier_code(code: str) -> str:
    """Puts a replay tier code in its canonical RT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RT-"):
        return clean
    return f"RT-{clean.replace(' ', '-')}"


def replay_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_replay_tier(score: float) -> str:
    """Names the band a replay tier score falls in."""
    if score < 35.9:
        return "low"
    if score < 46.7:
        return "medium"
    if score < 51.5:
        return "high"
    return "critical"


def replay_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
