"""Glossary term segments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlossaryTermSegmentStatus(StrEnum):
    """Where a glossary term segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlossaryTermSegment:
    """One glossary term segment, with what the planners need to act on it."""

    code: str
    label: str
    sample_rate: float
    batch_size: int
    threshold: float
    timezone: str
    discount: float
    weight: float
    status: GlossaryTermSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermSegmentStatus) -> bool:
        match self.status:
            case GlossaryTermSegmentStatus.PLANNED:
                return next_ == GlossaryTermSegmentStatus.SCHEDULED or next_ == GlossaryTermSegmentStatus.IN_PROGRESS
            case GlossaryTermSegmentStatus.SCHEDULED:
                return next_ == GlossaryTermSegmentStatus.COMPLETED or next_ == GlossaryTermSegmentStatus.CANCELLED
            case GlossaryTermSegmentStatus.IN_PROGRESS:
                return next_ == GlossaryTermSegmentStatus.COMPLETED or next_ == GlossaryTermSegmentStatus.CANCELLED
            case GlossaryTermSegmentStatus.COMPLETED:
                return next_ == GlossaryTermSegmentStatus.CANCELLED
        return False

    def move_to(self, next_: GlossaryTermSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) + self.threshold, 2)

    def copy(self) -> GlossaryTermSegment:
        return GlossaryTermSegment(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            threshold=self.threshold,
            timezone=self.timezone,
            discount=self.discount,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_glossary_term_segment(code: str, label: str) -> GlossaryTermSegment:
    """Starts a glossary term segment in status planned."""
    return GlossaryTermSegment(
        code=code,
        label=label,
        sample_rate=0.0,
        batch_size=0,
        threshold=0.0,
        timezone="",
        discount=0.0,
        weight=0.0,
        status=GlossaryTermSegmentStatus.PLANNED,
    )


class GlossaryTermSegmentRule(Protocol):
    """A rule a glossary term segment must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermSegment) -> list[str]: ...


@dataclass
class GlossaryTermSegmentBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermSegment) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermSegmentCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermSegmentLabelLengthRule:
    max_length: int

    def check(self, item: GlossaryTermSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermSegmentValidator:
    """Runs every rule of a glossary term segment."""

    rules: list[GlossaryTermSegmentRule]

    def validate(self, item: GlossaryTermSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_segment_validator() -> GlossaryTermSegmentValidator:
    return GlossaryTermSegmentValidator(
        rules=[GlossaryTermSegmentBatchSizeRangeRule(min=80, max=255), GlossaryTermSegmentCodePrefixRule(prefix="ACM"), GlossaryTermSegmentLabelLengthRule(max_length=80)],
    )


class GlossaryTermSegmentStore(Protocol):
    """Keeps glossary term segments by code."""

    def find(self, code: str) -> GlossaryTermSegment | None: ...

    def save(self, item: GlossaryTermSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermSegment]: ...


@dataclass
class MemoryGlossaryTermSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermSegment]
    order: list[str]

    def find(self, code: str) -> GlossaryTermSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermSegment) -> None:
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

    def list(self) -> list[GlossaryTermSegment]:
        out: list[GlossaryTermSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_segment_store() -> GlossaryTermSegmentStore:
    return MemoryGlossaryTermSegmentStore(items={}, order=[])


@dataclass
class CachedGlossaryTermSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermSegmentStore
    entries: dict[str, GlossaryTermSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermSegment]:
        return self.inner.list()


def new_cached_glossary_term_segment_store(
    inner: MemoryGlossaryTermSegmentStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermSegmentStore:
    return CachedGlossaryTermSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermSegmentQuery:
    """Selects glossary term segments. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermSegment]) -> list[GlossaryTermSegment]:
        matched: list[GlossaryTermSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_segments(
    store: GlossaryTermSegmentStore,
    query: GlossaryTermSegmentQuery,
) -> list[GlossaryTermSegment]:
    return query.apply(store.list())


class GlossaryTermSegmentStep(Protocol):
    """One step of the glossary term segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermSegment, value: float) -> float: ...


@dataclass
class PercentGlossaryTermSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlossaryTermSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlossaryTermSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelGlossaryTermSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlossaryTermSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlossaryTermSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlossaryTermSegmentEngine:
    """Runs the glossary term segment steps in order and keeps a trace of each."""

    steps: list[GlossaryTermSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlossaryTermSegment) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_glossary_term_segment_engine() -> GlossaryTermSegmentEngine:
    return GlossaryTermSegmentEngine(
        steps=[PercentGlossaryTermSegmentAdjuster(percent=11.8), TieredGlossaryTermSegmentAdjuster(bounds=[309.0, 1456.0, 5311.0], rates=[1.03, 0.87, 1.18]), MinimumGlossaryTermSegmentAdjuster(minimum=24.0), LabelGlossaryTermSegmentAdjuster(factors={"online": 1.09}), RoundingGlossaryTermSegmentAdjuster(step=1.0)],
        trace=[],
        floor=1.2,
        ceiling=6849.5,
    )


@dataclass
class GlossaryTermSegmentManager:
    """Moves glossary term segments through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermSegmentStore
    validator: GlossaryTermSegmentValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermSegmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermSegmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term segment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_glossary_term_segment_manager(store: GlossaryTermSegmentStore, clock: Clock) -> GlossaryTermSegmentManager:
    return GlossaryTermSegmentManager(
        store=store,
        validator=default_glossary_term_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_segment_engine(),
    )


def probe_glossary_term_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def glossary_term_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57518.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57518.0:
            break
        spent += amount
        accepted += 1
    return accepted
