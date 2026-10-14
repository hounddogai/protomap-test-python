"""Strict glossary term milestones: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class StrictGlossaryTermMilestoneStatus(StrEnum):
    """Where a strict glossary term milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictGlossaryTermMilestone:
    """A strict glossary term milestone as the glossary term team keeps it."""

    code: str
    name: str
    sequence: int
    phone: str
    capacity: int
    category: str
    owner_id: str
    partition: str
    feature_name: str
    attempts: int
    version: int
    status: StrictGlossaryTermMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictGlossaryTermMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictGlossaryTermMilestoneStatus) -> bool:
        match self.status:
            case StrictGlossaryTermMilestoneStatus.REQUESTED:
                match next_:
                    case StrictGlossaryTermMilestoneStatus.GRANTED:
                        return True
                return False
            case StrictGlossaryTermMilestoneStatus.GRANTED:
                match next_:
                    case StrictGlossaryTermMilestoneStatus.REVOKED | StrictGlossaryTermMilestoneStatus.EXPIRED:
                        return True
                return False
            case StrictGlossaryTermMilestoneStatus.REVOKED:
                match next_:
                    case StrictGlossaryTermMilestoneStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictGlossaryTermMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict glossary term milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(float(self.capacity) + float(self.sequence), 2)

    def copy(self) -> StrictGlossaryTermMilestone:
        return StrictGlossaryTermMilestone(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            phone=self.phone,
            capacity=self.capacity,
            category=self.category,
            owner_id=self.owner_id,
            partition=self.partition,
            feature_name=self.feature_name,
            attempts=self.attempts,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_glossary_term_milestone(code: str, name: str) -> StrictGlossaryTermMilestone:
    """Starts a strict glossary term milestone in status requested."""
    return StrictGlossaryTermMilestone(
        code=code,
        name=name,
        sequence=0,
        phone="",
        capacity=0,
        category="",
        owner_id="",
        partition="",
        feature_name="",
        attempts=0,
        version=0,
        status=StrictGlossaryTermMilestoneStatus.REQUESTED,
    )


class StrictGlossaryTermMilestoneRule(Protocol):
    """A rule a strict glossary term milestone must pass. Check returns its problems, or none."""

    def check(self, item: StrictGlossaryTermMilestone) -> list[str]: ...


@dataclass
class StrictGlossaryTermMilestonePhoneLengthRule:
    max_length: int

    def check(self, item: StrictGlossaryTermMilestone) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictGlossaryTermMilestoneSequenceRangeRule:
    min: int
    max: int

    def check(self, item: StrictGlossaryTermMilestone) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictGlossaryTermMilestoneRequiredPhoneRule:
    message: str

    def check(self, item: StrictGlossaryTermMilestone) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictGlossaryTermMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: StrictGlossaryTermMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictGlossaryTermMilestoneCategoryLengthRule:
    max_length: int

    def check(self, item: StrictGlossaryTermMilestone) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictGlossaryTermMilestoneRequiredCodeRule:
    message: str

    def check(self, item: StrictGlossaryTermMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictGlossaryTermMilestoneValidator:
    """Runs every rule of a strict glossary term milestone."""

    rules: list[StrictGlossaryTermMilestoneRule]

    def validate(self, item: StrictGlossaryTermMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictGlossaryTermMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictGlossaryTermMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_glossary_term_milestone_validator() -> StrictGlossaryTermMilestoneValidator:
    return StrictGlossaryTermMilestoneValidator(
        rules=[StrictGlossaryTermMilestonePhoneLengthRule(max_length=255), StrictGlossaryTermMilestoneSequenceRangeRule(min=120, max=86400), StrictGlossaryTermMilestoneRequiredPhoneRule(message="strict glossary term milestone needs a value"), StrictGlossaryTermMilestoneCodeLengthRule(max_length=64), StrictGlossaryTermMilestoneCategoryLengthRule(max_length=255), StrictGlossaryTermMilestoneRequiredCodeRule(message="strict glossary term milestone needs an entry")],
    )


class StrictGlossaryTermMilestoneStore(Protocol):
    """Keeps strict glossary term milestones by code."""

    def find(self, code: str) -> StrictGlossaryTermMilestone | None: ...

    def save(self, item: StrictGlossaryTermMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictGlossaryTermMilestone]: ...


@dataclass
class MemoryStrictGlossaryTermMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictGlossaryTermMilestone]
    order: list[str]

    def find(self, code: str) -> StrictGlossaryTermMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictGlossaryTermMilestone) -> None:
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

    def list(self) -> list[StrictGlossaryTermMilestone]:
        out: list[StrictGlossaryTermMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_glossary_term_milestone_store() -> StrictGlossaryTermMilestoneStore:
    return MemoryStrictGlossaryTermMilestoneStore(items={}, order=[])


@dataclass
class CachedStrictGlossaryTermMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictGlossaryTermMilestoneStore
    entries: dict[str, StrictGlossaryTermMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictGlossaryTermMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictGlossaryTermMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictGlossaryTermMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictGlossaryTermMilestone]:
        return self.inner.list()


def new_cached_strict_glossary_term_milestone_store(
    inner: MemoryStrictGlossaryTermMilestoneStore,
    ttl: int,
    clock: Clock,
) -> StrictGlossaryTermMilestoneStore:
    return CachedStrictGlossaryTermMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictGlossaryTermMilestoneQuery:
    """Selects strict glossary term milestones. Empty fields match all."""

    category: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictGlossaryTermMilestone) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictGlossaryTermMilestone]) -> list[StrictGlossaryTermMilestone]:
        matched: list[StrictGlossaryTermMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_glossary_term_milestones(
    store: StrictGlossaryTermMilestoneStore,
    query: StrictGlossaryTermMilestoneQuery,
) -> list[StrictGlossaryTermMilestone]:
    return query.apply(store.list())


class StrictGlossaryTermMilestoneStep(Protocol):
    """One step of the strict glossary term milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictGlossaryTermMilestone, value: float) -> float: ...


@dataclass
class TieredStrictGlossaryTermMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictGlossaryTermMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStrictGlossaryTermMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictGlossaryTermMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedStrictGlossaryTermMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictGlossaryTermMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictGlossaryTermMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictGlossaryTermMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictGlossaryTermMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictGlossaryTermMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryStrictGlossaryTermMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StrictGlossaryTermMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictGlossaryTermMilestoneEngine:
    """Runs the strict glossary term milestone steps in order and keeps a trace of each."""

    steps: list[StrictGlossaryTermMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictGlossaryTermMilestone) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictGlossaryTermMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_glossary_term_milestone_engine(flags: Registry) -> StrictGlossaryTermMilestoneEngine:
    return StrictGlossaryTermMilestoneEngine(
        steps=[TieredStrictGlossaryTermMilestoneAdjuster(bounds=[871.0, 4678.0], rates=[1.12, 1.13]), CapStrictGlossaryTermMilestoneAdjuster(cap=19507.0), FlaggedStrictGlossaryTermMilestoneAdjuster(flags=flags, flag="strict-glossary-term-milestone-global", percent=-7.0), MinimumStrictGlossaryTermMilestoneAdjuster(minimum=21.8), PercentStrictGlossaryTermMilestoneAdjuster(percent=-22.5), CategoryStrictGlossaryTermMilestoneAdjuster(factors={"south": 1.28, "retail": 0.93, "central": 0.9})],
        trace=[],
        floor=4.4,
        ceiling=54036.1,
    )


@dataclass
class StrictGlossaryTermMilestoneManager:
    """Moves strict glossary term milestones through their life cycle and keeps a journal of what it did."""

    store: StrictGlossaryTermMilestoneStore
    validator: StrictGlossaryTermMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: StrictGlossaryTermMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict glossary term milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictGlossaryTermMilestoneStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict glossary term milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictGlossaryTermMilestoneStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict glossary term milestone {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_strict_glossary_term_milestone_manager(
    store: StrictGlossaryTermMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> StrictGlossaryTermMilestoneManager:
    return StrictGlossaryTermMilestoneManager(
        store=store,
        validator=default_strict_glossary_term_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_glossary_term_milestone_engine(flags),
    )


def classify_strict_glossary_term_milestone(score: float) -> str:
    """Names the band a strict glossary term milestone score falls in."""
    if score < 75.6:
        return "high"
    if score < 97.7:
        return "minimal"
    return "elevated"


def strict_glossary_term_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61797.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61797.0:
            break
        spent += amount
        accepted += 1
    return accepted
