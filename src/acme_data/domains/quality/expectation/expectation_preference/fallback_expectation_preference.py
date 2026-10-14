"""Fallback expectation preferences: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackExpectationPreferenceStatus(StrEnum):
    """Where a fallback expectation preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackExpectationPreference:
    """A fallback expectation preference. Its code is unique within a tenant."""

    code: str
    name: str
    discount: float
    ratio: float
    threshold: float
    checksum: str
    accuracy: float
    pinned: bool
    revision: int
    status: FallbackExpectationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExpectationPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackExpectationPreferenceStatus) -> bool:
        match self.status:
            case FallbackExpectationPreferenceStatus.CREATED:
                match next_:
                    case FallbackExpectationPreferenceStatus.VALIDATED:
                        return True
                return False
            case FallbackExpectationPreferenceStatus.VALIDATED:
                match next_:
                    case FallbackExpectationPreferenceStatus.PUBLISHED:
                        return True
                return False
            case FallbackExpectationPreferenceStatus.PUBLISHED:
                return next_ == FallbackExpectationPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: FallbackExpectationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback expectation preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'fallback expectation preference'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.threshold - self.accuracy, 2)

    def copy(self) -> FallbackExpectationPreference:
        return FallbackExpectationPreference(
            code=self.code,
            name=self.name,
            discount=self.discount,
            ratio=self.ratio,
            threshold=self.threshold,
            checksum=self.checksum,
            accuracy=self.accuracy,
            pinned=self.pinned,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_expectation_preference(code: str, name: str) -> FallbackExpectationPreference:
    """Starts a fallback expectation preference in status created."""
    return FallbackExpectationPreference(
        code=code,
        name=name,
        discount=0.0,
        ratio=0.0,
        threshold=0.0,
        checksum="",
        accuracy=0.0,
        pinned=False,
        revision=0,
        status=FallbackExpectationPreferenceStatus.CREATED,
    )


class FallbackExpectationPreferenceRule(Protocol):
    """A rule a fallback expectation preference must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExpectationPreference) -> list[str]: ...


@dataclass
class FallbackExpectationPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: FallbackExpectationPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackExpectationPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: FallbackExpectationPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExpectationPreferenceRequiredNameRule:
    message: str

    def check(self, item: FallbackExpectationPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExpectationPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackExpectationPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class FallbackExpectationPreferenceValidator:
    """Runs every rule of a fallback expectation preference."""

    rules: list[FallbackExpectationPreferenceRule]

    def validate(self, item: FallbackExpectationPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackExpectationPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExpectationPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_expectation_preference_validator() -> FallbackExpectationPreferenceValidator:
    return FallbackExpectationPreferenceValidator(
        rules=[FallbackExpectationPreferenceCodePrefixRule(prefix="ACM"), FallbackExpectationPreferenceCodeLengthRule(max_length=255), FallbackExpectationPreferenceRequiredNameRule(message="fallback expectation preference needs an entry"), FallbackExpectationPreferenceAllowedCodeRule(allowed=["regional", "rolling"])],
    )


class FallbackExpectationPreferenceStore(Protocol):
    """Keeps fallback expectation preferences by code."""

    def find(self, code: str) -> FallbackExpectationPreference | None: ...

    def save(self, item: FallbackExpectationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExpectationPreference]: ...


@dataclass
class MemoryFallbackExpectationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExpectationPreference]
    order: list[str]

    def find(self, code: str) -> FallbackExpectationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExpectationPreference) -> None:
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

    def list(self) -> list[FallbackExpectationPreference]:
        out: list[FallbackExpectationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_expectation_preference_store() -> FallbackExpectationPreferenceStore:
    return MemoryFallbackExpectationPreferenceStore(items={}, order=[])


@dataclass
class CachedFallbackExpectationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExpectationPreferenceStore
    entries: dict[str, FallbackExpectationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExpectationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExpectationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExpectationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExpectationPreference]:
        return self.inner.list()


def new_cached_fallback_expectation_preference_store(
    inner: MemoryFallbackExpectationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> FallbackExpectationPreferenceStore:
    return CachedFallbackExpectationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExpectationPreferenceQuery:
    """Selects fallback expectation preferences. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExpectationPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExpectationPreference]) -> list[FallbackExpectationPreference]:
        matched: list[FallbackExpectationPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_expectation_preferences(
    store: FallbackExpectationPreferenceStore,
    query: FallbackExpectationPreferenceQuery,
) -> list[FallbackExpectationPreference]:
    return query.apply(store.list())


class FallbackExpectationPreferenceStep(Protocol):
    """One step of the fallback expectation preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExpectationPreference, value: float) -> float: ...


@dataclass
class CapFallbackExpectationPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackExpectationPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackExpectationPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackExpectationPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameFallbackExpectationPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackExpectationPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackExpectationPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackExpectationPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentFallbackExpectationPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackExpectationPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackExpectationPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackExpectationPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackExpectationPreferenceEngine:
    """Runs the fallback expectation preference steps in order and keeps a trace of each."""

    steps: list[FallbackExpectationPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackExpectationPreference) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[FallbackExpectationPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_expectation_preference_engine() -> FallbackExpectationPreferenceEngine:
    return FallbackExpectationPreferenceEngine(
        steps=[CapFallbackExpectationPreferenceAdjuster(cap=30333.0), RoundingFallbackExpectationPreferenceAdjuster(step=0.1), NameFallbackExpectationPreferenceAdjuster(factors={"south": 0.78}), TieredFallbackExpectationPreferenceAdjuster(bounds=[2020.0, 5301.0, 6637.0], rates=[0.91, 0.85, 0.8]), PercentFallbackExpectationPreferenceAdjuster(percent=-19.9), MinimumFallbackExpectationPreferenceAdjuster(minimum=16.0)],
        trace=[],
        floor=2.0,
        ceiling=50950.1,
    )


@dataclass
class FallbackExpectationPreferenceView:
    """How screens and exports show a fallback expectation preference."""

    code: str
    name_text: str
    discount: str
    ratio: str
    threshold: str
    checksum: str
    accuracy: str
    pinned: str
    revision: str
    status_label: str


def to_fallback_expectation_preference_view(
    item: FallbackExpectationPreference,
) -> FallbackExpectationPreferenceView:
    return FallbackExpectationPreferenceView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 80),
        discount=format(item.discount, ".2f"),
        ratio=format(item.ratio, ".2f"),
        threshold=format(item.threshold, ".2f"),
        checksum=item.checksum,
        accuracy=format(item.accuracy, ".2f"),
        pinned=f"{item.pinned}",
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_expectation_preference_views(
    items: list[FallbackExpectationPreference],
) -> list[FallbackExpectationPreferenceView]:
    views: list[FallbackExpectationPreferenceView] = []
    for item in items:
        views.append(to_fallback_expectation_preference_view(item))
    return views


def sum_fallback_expectation_preference_view(view: FallbackExpectationPreferenceView) -> float:
    parsed_discount = float(view.discount)
    parsed_ratio = float(view.ratio)
    parsed_threshold = float(view.threshold)
    return parsed_discount + parsed_ratio + parsed_threshold


@dataclass
class FallbackExpectationPreferenceCoordinator:
    """Moves fallback expectation preferences through their life cycle and keeps a journal of what it did."""

    store: FallbackExpectationPreferenceStore
    validator: FallbackExpectationPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: FallbackExpectationPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback expectation preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackExpectationPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback expectation preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackExpectationPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback expectation preference {code} not found")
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


def new_fallback_expectation_preference_coordinator(
    store: FallbackExpectationPreferenceStore,
    clock: Clock,
) -> FallbackExpectationPreferenceCoordinator:
    return FallbackExpectationPreferenceCoordinator(
        store=store,
        validator=default_fallback_expectation_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_expectation_preference_engine(),
    )


def fallback_expectation_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def fallback_expectation_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95855.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95855.0:
            break
        spent += amount
        accepted += 1
    return accepted
