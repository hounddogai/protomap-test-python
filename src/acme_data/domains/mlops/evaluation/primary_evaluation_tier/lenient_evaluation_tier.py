"""Lenient evaluation tiers: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientEvaluationTierStatus(StrEnum):
    """Where a lenient evaluation tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientEvaluationTier:
    """One lenient evaluation tier, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    notes: str
    weight: float
    amount: float
    minimum: float
    rate: float
    archived: bool
    maximum: float
    visible: bool
    status: LenientEvaluationTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientEvaluationTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientEvaluationTierStatus) -> bool:
        match self.status:
            case LenientEvaluationTierStatus.OPEN:
                match next_:
                    case LenientEvaluationTierStatus.RESOLVED | LenientEvaluationTierStatus.ARCHIVED:
                        return True
                return False
            case LenientEvaluationTierStatus.IN_REVIEW:
                return next_ == LenientEvaluationTierStatus.REOPENED
            case LenientEvaluationTierStatus.RESOLVED:
                match next_:
                    case LenientEvaluationTierStatus.REOPENED | LenientEvaluationTierStatus.ARCHIVED:
                        return True
                return False
            case LenientEvaluationTierStatus.REOPENED:
                return next_ == LenientEvaluationTierStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientEvaluationTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient evaluation tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_load(self) -> float:
        return round(self.weight * self.amount, 2)

    def copy(self) -> LenientEvaluationTier:
        return LenientEvaluationTier(
            code=self.code,
            label=self.label,
            active=self.active,
            notes=self.notes,
            weight=self.weight,
            amount=self.amount,
            minimum=self.minimum,
            rate=self.rate,
            archived=self.archived,
            maximum=self.maximum,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_evaluation_tier(code: str, label: str) -> LenientEvaluationTier:
    """Starts a lenient evaluation tier in status open."""
    return LenientEvaluationTier(
        code=code,
        label=label,
        active=False,
        notes="",
        weight=0.0,
        amount=0.0,
        minimum=0.0,
        rate=0.0,
        archived=False,
        maximum=0.0,
        visible=False,
        status=LenientEvaluationTierStatus.OPEN,
    )


class LenientEvaluationTierRule(Protocol):
    """A rule a lenient evaluation tier must pass. Check returns its problems, or none."""

    def check(self, item: LenientEvaluationTier) -> list[str]: ...


@dataclass
class LenientEvaluationTierRequiredNotesRule:
    message: str

    def check(self, item: LenientEvaluationTier) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientEvaluationTierAmountRangeRule:
    min: float
    max: float

    def check(self, item: LenientEvaluationTier) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientEvaluationTierRequiredCodeRule:
    message: str

    def check(self, item: LenientEvaluationTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientEvaluationTierValidator:
    """Runs every rule of a lenient evaluation tier."""

    rules: list[LenientEvaluationTierRule]

    def validate(self, item: LenientEvaluationTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientEvaluationTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientEvaluationTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_evaluation_tier_validator() -> LenientEvaluationTierValidator:
    return LenientEvaluationTierValidator(
        rules=[LenientEvaluationTierRequiredNotesRule(message="lenient evaluation tier needs an entry"), LenientEvaluationTierAmountRangeRule(min=5.8, max=4072.6), LenientEvaluationTierRequiredCodeRule(message="lenient evaluation tier needs a value")],
    )


class LenientEvaluationTierStore(Protocol):
    """Keeps lenient evaluation tiers by code."""

    def find(self, code: str) -> LenientEvaluationTier | None: ...

    def save(self, item: LenientEvaluationTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientEvaluationTier]: ...


@dataclass
class MemoryLenientEvaluationTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientEvaluationTier]
    order: list[str]

    def find(self, code: str) -> LenientEvaluationTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientEvaluationTier) -> None:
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

    def list(self) -> list[LenientEvaluationTier]:
        out: list[LenientEvaluationTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_evaluation_tier_store() -> LenientEvaluationTierStore:
    return MemoryLenientEvaluationTierStore(items={}, order=[])


@dataclass
class CachedLenientEvaluationTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientEvaluationTierStore
    entries: dict[str, LenientEvaluationTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientEvaluationTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientEvaluationTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientEvaluationTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientEvaluationTier]:
        return self.inner.list()


def new_cached_lenient_evaluation_tier_store(
    inner: MemoryLenientEvaluationTierStore,
    ttl: int,
    clock: Clock,
) -> LenientEvaluationTierStore:
    return CachedLenientEvaluationTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientEvaluationTierQuery:
    """Selects lenient evaluation tiers. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientEvaluationTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientEvaluationTier]) -> list[LenientEvaluationTier]:
        matched: list[LenientEvaluationTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_evaluation_tiers(
    store: LenientEvaluationTierStore,
    query: LenientEvaluationTierQuery,
) -> list[LenientEvaluationTier]:
    return query.apply(store.list())


class LenientEvaluationTierFactor(Protocol):
    """One step of the lenient evaluation tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientEvaluationTier, value: float) -> float: ...


@dataclass
class TieredLenientEvaluationTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientEvaluationTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelLenientEvaluationTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientEvaluationTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientEvaluationTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientEvaluationTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientEvaluationTierEngine:
    """Runs the lenient evaluation tier steps in order and keeps a trace of each."""

    steps: list[LenientEvaluationTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientEvaluationTier) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[LenientEvaluationTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_evaluation_tier_engine() -> LenientEvaluationTierEngine:
    return LenientEvaluationTierEngine(
        steps=[TieredLenientEvaluationTierAdjuster(bounds=[2114.0, 4628.0, 9231.0], rates=[1.02, 1.03, 1.11]), LabelLenientEvaluationTierAdjuster(factors={"north": 1.13, "south": 1.24, "central": 0.77}), RoundingLenientEvaluationTierAdjuster(step=0.5)],
        trace=[],
        floor=2.8,
        ceiling=47798.9,
    )


def lenient_evaluation_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38395.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38395.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_evaluation_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-evaluation-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_evaluation_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_evaluation_tier_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
