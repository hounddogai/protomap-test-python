"""Consent batches: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ConsentBatchStatus(StrEnum):
    """Where a consent batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsentBatch:
    """One consent batch, with what the planners need to act on it."""

    code: str
    name: str
    tags: list[str]
    phone: str
    external_ref: str
    segment: str
    floor_value: float
    unit: str
    drift: float
    score: float
    status: ConsentBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsentBatchStatus) -> bool:
        match self.status:
            case ConsentBatchStatus.DRAFT:
                match next_:
                    case ConsentBatchStatus.PENDING | ConsentBatchStatus.SUSPENDED:
                        return True
                return False
            case ConsentBatchStatus.PENDING:
                return next_ == ConsentBatchStatus.SUSPENDED or next_ == ConsentBatchStatus.CLOSED
            case ConsentBatchStatus.ACTIVE:
                return next_ == ConsentBatchStatus.SUSPENDED
            case ConsentBatchStatus.SUSPENDED:
                match next_:
                    case ConsentBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(self.floor_value - self.score, 2)

    def copy(self) -> ConsentBatch:
        return ConsentBatch(
            code=self.code,
            name=self.name,
            tags=self.tags,
            phone=self.phone,
            external_ref=self.external_ref,
            segment=self.segment,
            floor_value=self.floor_value,
            unit=self.unit,
            drift=self.drift,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_consent_batch(code: str, name: str) -> ConsentBatch:
    """Starts a consent batch in status draft."""
    return ConsentBatch(
        code=code,
        name=name,
        tags=[],
        phone="",
        external_ref="",
        segment="",
        floor_value=0.0,
        unit="",
        drift=0.0,
        score=0.0,
        status=ConsentBatchStatus.DRAFT,
    )


class ConsentBatchRule(Protocol):
    """A rule a consent batch must pass. Check returns its problems, or none."""

    def check(self, item: ConsentBatch) -> list[str]: ...


@dataclass
class ConsentBatchFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ConsentBatch) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ConsentBatchScoreRangeRule:
    min: float
    max: float

    def check(self, item: ConsentBatch) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class ConsentBatchCodeLengthRule:
    max_length: int

    def check(self, item: ConsentBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentBatchPhoneLengthRule:
    max_length: int

    def check(self, item: ConsentBatch) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentBatchValidator:
    """Runs every rule of a consent batch."""

    rules: list[ConsentBatchRule]

    def validate(self, item: ConsentBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_batch_validator() -> ConsentBatchValidator:
    return ConsentBatchValidator(
        rules=[ConsentBatchFloorValueRangeRule(min=8.6, max=4723.2), ConsentBatchScoreRangeRule(min=4.8, max=2977.7), ConsentBatchCodeLengthRule(max_length=32), ConsentBatchPhoneLengthRule(max_length=120)],
    )


class ConsentBatchStore(Protocol):
    """Keeps consent batches by code."""

    def find(self, code: str) -> ConsentBatch | None: ...

    def save(self, item: ConsentBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentBatch]: ...


@dataclass
class MemoryConsentBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentBatch]
    order: list[str]

    def find(self, code: str) -> ConsentBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentBatch) -> None:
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

    def list(self) -> list[ConsentBatch]:
        out: list[ConsentBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_batch_store() -> ConsentBatchStore:
    return MemoryConsentBatchStore(items={}, order=[])


@dataclass
class CachedConsentBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentBatchStore
    entries: dict[str, ConsentBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentBatch]:
        return self.inner.list()


def new_cached_consent_batch_store(inner: MemoryConsentBatchStore, ttl: int, clock: Clock) -> ConsentBatchStore:
    return CachedConsentBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentBatchQuery:
    """Selects consent batches. Empty fields match all."""

    segment: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentBatch) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentBatch]) -> list[ConsentBatch]:
        matched: list[ConsentBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_batches(store: ConsentBatchStore, query: ConsentBatchQuery) -> list[ConsentBatch]:
    return query.apply(store.list())


class ConsentBatchModifier(Protocol):
    """One step of the consent batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentBatch, value: float) -> float: ...


@dataclass
class PercentConsentBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsentBatchFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ConsentBatch, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class SegmentConsentBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ConsentBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedConsentBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConsentBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumConsentBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConsentBatchEngine:
    """Runs the consent batch steps in order and keeps a trace of each."""

    steps: list[ConsentBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsentBatch) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consent_batch_engine(flags: Registry) -> ConsentBatchEngine:
    return ConsentBatchEngine(
        steps=[PercentConsentBatchAdjuster(percent=-8.6), ConsentBatchFloorValueOffsetAdjuster(weight=1.61), SegmentConsentBatchAdjuster(factors={"central": 0.95, "east": 1.31}), FlaggedConsentBatchAdjuster(flags=flags, flag="consent-batch-seasonal", percent=1.2), RoundingConsentBatchAdjuster(step=0.25), MinimumConsentBatchAdjuster(minimum=1.3)],
        trace=[],
        floor=1.9,
        ceiling=80332.3,
    )


@dataclass
class ConsentBatchView:
    """How screens and exports show a consent batch."""

    code_text: str
    name: str
    phone: str
    external_ref: str
    segment: str
    floor_value: str
    unit: str
    drift: str
    score_text: str
    status_label: str


def to_consent_batch_view(item: ConsentBatch) -> ConsentBatchView:
    return ConsentBatchView(
        code_text=item.code,
        name=truncate(item.name, 64),
        phone=item.phone,
        external_ref=truncate(item.external_ref, 40),
        segment=item.segment,
        floor_value=format(item.floor_value, ".2f"),
        unit=item.unit,
        drift=format(item.drift, ".2f"),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_consent_batch_views(items: list[ConsentBatch]) -> list[ConsentBatchView]:
    views: list[ConsentBatchView] = []
    for item in items:
        views.append(to_consent_batch_view(item))
    return views


def sum_consent_batch_view(view: ConsentBatchView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_drift = float(view.drift)
    parsed_score = float(view.score_text)
    return parsed_floor_value + parsed_drift + parsed_score


@dataclass
class ConsentBatchCoordinator:
    """Moves consent batches through their life cycle and keeps a journal of what it did."""

    store: ConsentBatchStore
    validator: ConsentBatchValidator
    clock: Clock
    journal: list[str]
    engine: ConsentBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentBatchStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentBatchStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent batch {code} not found")
        result = self.engine.run(item)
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


def new_consent_batch_coordinator(
    store: ConsentBatchStore,
    clock: Clock,
    flags: Registry,
) -> ConsentBatchCoordinator:
    return ConsentBatchCoordinator(
        store=store,
        validator=default_consent_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_batch_engine(flags),
    )


def merge_consent_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consent_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
