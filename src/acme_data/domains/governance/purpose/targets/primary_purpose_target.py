"""Primary purpose targets: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PrimaryPurposeTargetStatus(StrEnum):
    """Where a primary purpose target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryPurposeTarget:
    """The record of a primary purpose target and its current status."""

    code: str
    label: str
    category: str
    retries: int
    country: str
    watermark: int
    status: PrimaryPurposeTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPurposeTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPurposeTargetStatus) -> bool:
        match self.status:
            case PrimaryPurposeTargetStatus.PLANNED:
                return next_ == PrimaryPurposeTargetStatus.COMPLETED
            case PrimaryPurposeTargetStatus.SCHEDULED:
                match next_:
                    case PrimaryPurposeTargetStatus.IN_PROGRESS | PrimaryPurposeTargetStatus.COMPLETED:
                        return True
                return False
            case PrimaryPurposeTargetStatus.IN_PROGRESS:
                match next_:
                    case PrimaryPurposeTargetStatus.COMPLETED:
                        return True
                return False
            case PrimaryPurposeTargetStatus.COMPLETED:
                match next_:
                    case PrimaryPurposeTargetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryPurposeTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary purpose target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(float(self.retries) - float(self.watermark), 2)

    def copy(self) -> PrimaryPurposeTarget:
        return PrimaryPurposeTarget(
            code=self.code,
            label=self.label,
            category=self.category,
            retries=self.retries,
            country=self.country,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_purpose_target(code: str, label: str) -> PrimaryPurposeTarget:
    """Starts a primary purpose target in status planned."""
    return PrimaryPurposeTarget(
        code=code,
        label=label,
        category="",
        retries=0,
        country="",
        watermark=0,
        status=PrimaryPurposeTargetStatus.PLANNED,
    )


class PrimaryPurposeTargetRule(Protocol):
    """A rule a primary purpose target must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryPurposeTarget) -> list[str]: ...


@dataclass
class PrimaryPurposeTargetWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryPurposeTarget) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryPurposeTargetCategoryLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeTarget) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeTargetRequiredCategoryRule:
    message: str

    def check(self, item: PrimaryPurposeTarget) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPurposeTargetLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeTargetCountryLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeTarget) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeTargetValidator:
    """Runs every rule of a primary purpose target."""

    rules: list[PrimaryPurposeTargetRule]

    def validate(self, item: PrimaryPurposeTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryPurposeTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryPurposeTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_purpose_target_validator() -> PrimaryPurposeTargetValidator:
    return PrimaryPurposeTargetValidator(
        rules=[PrimaryPurposeTargetWatermarkRangeRule(min=64, max=1000), PrimaryPurposeTargetCategoryLengthRule(max_length=255), PrimaryPurposeTargetRequiredCategoryRule(message="primary purpose target needs this field"), PrimaryPurposeTargetLabelLengthRule(max_length=80), PrimaryPurposeTargetCountryLengthRule(max_length=80)],
    )


class PrimaryPurposeTargetStore(Protocol):
    """Keeps primary purpose targets by code."""

    def find(self, code: str) -> PrimaryPurposeTarget | None: ...

    def save(self, item: PrimaryPurposeTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPurposeTarget]: ...


@dataclass
class MemoryPrimaryPurposeTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPurposeTarget]
    order: list[str]

    def find(self, code: str) -> PrimaryPurposeTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPurposeTarget) -> None:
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

    def list(self) -> list[PrimaryPurposeTarget]:
        out: list[PrimaryPurposeTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_purpose_target_store() -> PrimaryPurposeTargetStore:
    return MemoryPrimaryPurposeTargetStore(items={}, order=[])


@dataclass
class CachedPrimaryPurposeTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPurposeTargetStore
    entries: dict[str, PrimaryPurposeTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPurposeTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPurposeTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPurposeTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPurposeTarget]:
        return self.inner.list()


def new_cached_primary_purpose_target_store(
    inner: MemoryPrimaryPurposeTargetStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPurposeTargetStore:
    return CachedPrimaryPurposeTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPurposeTargetQuery:
    """Selects primary purpose targets. Empty fields match all."""

    category: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPurposeTarget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPurposeTarget]) -> list[PrimaryPurposeTarget]:
        matched: list[PrimaryPurposeTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_purpose_targets(
    store: PrimaryPurposeTargetStore,
    query: PrimaryPurposeTargetQuery,
) -> list[PrimaryPurposeTarget]:
    return query.apply(store.list())


class PrimaryPurposeTargetStep(Protocol):
    """One step of the primary purpose target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPurposeTarget, value: float) -> float: ...


@dataclass
class PercentPrimaryPurposeTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryPurposeTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryPurposeTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryPurposeTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryPurposeTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryPurposeTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryPrimaryPurposeTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PrimaryPurposeTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPrimaryPurposeTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryPurposeTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryPurposeTargetRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: PrimaryPurposeTarget, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PrimaryPurposeTargetEngine:
    """Runs the primary purpose target steps in order and keeps a trace of each."""

    steps: list[PrimaryPurposeTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryPurposeTarget) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[PrimaryPurposeTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_purpose_target_engine(flags: Registry) -> PrimaryPurposeTargetEngine:
    return PrimaryPurposeTargetEngine(
        steps=[PercentPrimaryPurposeTargetAdjuster(percent=15.3), CapPrimaryPurposeTargetAdjuster(cap=20422.0), FlaggedPrimaryPurposeTargetAdjuster(flags=flags, flag="primary-purpose-target-weighted", percent=-7.2), CategoryPrimaryPurposeTargetAdjuster(factors={"east": 1.4}), RoundingPrimaryPurposeTargetAdjuster(step=0.05), PrimaryPurposeTargetRetriesOffsetAdjuster(weight=1.29)],
        trace=[],
        floor=2.2,
        ceiling=20388.4,
    )


@dataclass
class PrimaryPurposeTargetCoordinator:
    """Moves primary purpose targets through their life cycle and keeps a journal of what it did."""

    store: PrimaryPurposeTargetStore
    validator: PrimaryPurposeTargetValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryPurposeTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose target {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryPurposeTargetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryPurposeTargetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose target {code} not found")
        result = self.engine.price(item)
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


def new_primary_purpose_target_coordinator(
    store: PrimaryPurposeTargetStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryPurposeTargetCoordinator:
    return PrimaryPurposeTargetCoordinator(
        store=store,
        validator=default_primary_purpose_target_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_purpose_target_engine(flags),
    )


def primary_purpose_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_primary_purpose_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
