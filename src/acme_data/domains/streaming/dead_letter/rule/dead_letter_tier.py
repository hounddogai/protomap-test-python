"""Dead letter tiers: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DeadLetterTierStatus(StrEnum):
    """Where a dead letter tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeadLetterTier:
    """One dead letter tier, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    owner_team: str
    ratio: float
    status: DeadLetterTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterTierStatus) -> bool:
        match self.status:
            case DeadLetterTierStatus.NEW:
                return next_ == DeadLetterTierStatus.RUNNING
            case DeadLetterTierStatus.QUEUED:
                return next_ == DeadLetterTierStatus.DONE
            case DeadLetterTierStatus.RUNNING:
                match next_:
                    case DeadLetterTierStatus.FAILED:
                        return True
                return False
            case DeadLetterTierStatus.DONE:
                match next_:
                    case DeadLetterTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'dead letter tier'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.ends_at) - self.ratio, 2)

    def copy(self) -> DeadLetterTier:
        return DeadLetterTier(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            owner_team=self.owner_team,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_dead_letter_tier(code: str, title: str) -> DeadLetterTier:
    """Starts a dead letter tier in status new."""
    return DeadLetterTier(
        code=code,
        title=title,
        ends_at=0,
        owner_team="",
        ratio=0.0,
        status=DeadLetterTierStatus.NEW,
    )


class DeadLetterTierRule(Protocol):
    """A rule a dead letter tier must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterTier) -> list[str]: ...


@dataclass
class DeadLetterTierEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterTier) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterTierRequiredOwnerTeamRule:
    message: str

    def check(self, item: DeadLetterTier) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterTierRequiredTitleRule:
    message: str

    def check(self, item: DeadLetterTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterTierValidator:
    """Runs every rule of a dead letter tier."""

    rules: list[DeadLetterTierRule]

    def validate(self, item: DeadLetterTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_tier_validator() -> DeadLetterTierValidator:
    return DeadLetterTierValidator(
        rules=[DeadLetterTierEndsAtRangeRule(min=80, max=255), DeadLetterTierRequiredOwnerTeamRule(message="dead letter tier needs an entry"), DeadLetterTierRequiredTitleRule(message="dead letter tier needs an entry")],
    )


class DeadLetterTierStore(Protocol):
    """Keeps dead letter tiers by code."""

    def find(self, code: str) -> DeadLetterTier | None: ...

    def save(self, item: DeadLetterTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterTier]: ...


@dataclass
class MemoryDeadLetterTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterTier]
    order: list[str]

    def find(self, code: str) -> DeadLetterTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterTier) -> None:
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

    def list(self) -> list[DeadLetterTier]:
        out: list[DeadLetterTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_tier_store() -> DeadLetterTierStore:
    return MemoryDeadLetterTierStore(items={}, order=[])


@dataclass
class CachedDeadLetterTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterTierStore
    entries: dict[str, DeadLetterTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterTier]:
        return self.inner.list()


def new_cached_dead_letter_tier_store(
    inner: MemoryDeadLetterTierStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterTierStore:
    return CachedDeadLetterTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterTierQuery:
    """Selects dead letter tiers. Empty fields match all."""

    owner_team: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterTier) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterTier]) -> list[DeadLetterTier]:
        matched: list[DeadLetterTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_tiers(store: DeadLetterTierStore, query: DeadLetterTierQuery) -> list[DeadLetterTier]:
    return query.apply(store.list())


class DeadLetterTierModifier(Protocol):
    """One step of the dead letter tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterTier, value: float) -> float: ...


@dataclass
class FlaggedDeadLetterTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDeadLetterTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDeadLetterTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeadLetterTierEngine:
    """Runs the dead letter tier steps in order and keeps a trace of each."""

    steps: list[DeadLetterTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeadLetterTier) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[DeadLetterTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dead_letter_tier_engine(flags: Registry) -> DeadLetterTierEngine:
    return DeadLetterTierEngine(
        steps=[FlaggedDeadLetterTierAdjuster(flags=flags, flag="dead-letter-tier-weighted", percent=9.8), MinimumDeadLetterTierAdjuster(minimum=36.2), TieredDeadLetterTierAdjuster(bounds=[4693.0, 6575.0, 8207.0], rates=[1.09, 1.03, 0.98])],
        trace=[],
        floor=1.1,
        ceiling=9079.8,
    )


@dataclass
class DeadLetterTierView:
    """How screens and exports show a dead letter tier."""

    code: str
    title: str
    ends_at_text: str
    owner_team_text: str
    ratio: str
    status_label: str


def to_dead_letter_tier_view(item: DeadLetterTier) -> DeadLetterTierView:
    return DeadLetterTierView(
        code=item.code,
        title=truncate(item.title, 40),
        ends_at_text=str(item.ends_at),
        owner_team_text=item.owner_team,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_tier_views(items: list[DeadLetterTier]) -> list[DeadLetterTierView]:
    views: list[DeadLetterTierView] = []
    for item in items:
        views.append(to_dead_letter_tier_view(item))
    return views


def sum_dead_letter_tier_view(view: DeadLetterTierView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_ratio = float(view.ratio)
    return float(parsed_ends_at) + parsed_ratio


@dataclass
class DeadLetterTierManager:
    """Moves dead letter tiers through their life cycle and keeps a journal of what it did."""

    store: DeadLetterTierStore
    validator: DeadLetterTierValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterTierStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterTierStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter tier {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_dead_letter_tier_manager(
    store: DeadLetterTierStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterTierManager:
    return DeadLetterTierManager(
        store=store,
        validator=default_dead_letter_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_tier_engine(flags),
    )


def dead_letter_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_dead_letter_tier(score: float) -> str:
    """Names the band a dead letter tier score falls in."""
    if score < 64.8:
        return "critical"
    if score < 86.6:
        return "high"
    if score < 93.2:
        return "elevated"
    return "low"


def probe_dead_letter_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def dead_letter_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53369.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53369.0:
            break
        spent += amount
        accepted += 1
    return accepted
