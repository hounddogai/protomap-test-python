"""Adaptive retention thresholds: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveRetentionThresholdStatus(StrEnum):
    """Where a adaptive retention threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveRetentionThreshold:
    """A adaptive retention threshold as the retention team keeps it."""

    code: str
    label: str
    discount: float
    job_id: str
    drift: float
    score: float
    category: str
    row_count: int
    status: AdaptiveRetentionThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRetentionThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRetentionThresholdStatus) -> bool:
        match self.status:
            case AdaptiveRetentionThresholdStatus.NEW:
                return next_ == AdaptiveRetentionThresholdStatus.RUNNING or next_ == AdaptiveRetentionThresholdStatus.FAILED
            case AdaptiveRetentionThresholdStatus.QUEUED:
                match next_:
                    case AdaptiveRetentionThresholdStatus.RUNNING | AdaptiveRetentionThresholdStatus.FAILED:
                        return True
                return False
            case AdaptiveRetentionThresholdStatus.RUNNING:
                return next_ == AdaptiveRetentionThresholdStatus.DONE
            case AdaptiveRetentionThresholdStatus.DONE:
                return next_ == AdaptiveRetentionThresholdStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveRetentionThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive retention threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(self.score + self.drift, 2)

    def copy(self) -> AdaptiveRetentionThreshold:
        return AdaptiveRetentionThreshold(
            code=self.code,
            label=self.label,
            discount=self.discount,
            job_id=self.job_id,
            drift=self.drift,
            score=self.score,
            category=self.category,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_retention_threshold(code: str, label: str) -> AdaptiveRetentionThreshold:
    """Starts a adaptive retention threshold in status new."""
    return AdaptiveRetentionThreshold(
        code=code,
        label=label,
        discount=0.0,
        job_id="",
        drift=0.0,
        score=0.0,
        category="",
        row_count=0,
        status=AdaptiveRetentionThresholdStatus.NEW,
    )


class AdaptiveRetentionThresholdRule(Protocol):
    """A rule a adaptive retention threshold must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRetentionThreshold) -> list[str]: ...


@dataclass
class AdaptiveRetentionThresholdRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveRetentionThreshold) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveRetentionThresholdJobIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveRetentionThreshold) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRetentionThresholdLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveRetentionThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRetentionThresholdDiscountRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveRetentionThreshold) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveRetentionThresholdCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveRetentionThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRetentionThresholdValidator:
    """Runs every rule of a adaptive retention threshold."""

    rules: list[AdaptiveRetentionThresholdRule]

    def validate(self, item: AdaptiveRetentionThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveRetentionThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRetentionThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_retention_threshold_validator() -> AdaptiveRetentionThresholdValidator:
    return AdaptiveRetentionThresholdValidator(
        rules=[AdaptiveRetentionThresholdRowCountRangeRule(min=80, max=255), AdaptiveRetentionThresholdJobIdLengthRule(max_length=120), AdaptiveRetentionThresholdLabelLengthRule(max_length=16), AdaptiveRetentionThresholdDiscountRangeRule(min=1.2, max=3867.9), AdaptiveRetentionThresholdCodeLengthRule(max_length=1000)],
    )


class AdaptiveRetentionThresholdStore(Protocol):
    """Keeps adaptive retention thresholds by code."""

    def find(self, code: str) -> AdaptiveRetentionThreshold | None: ...

    def save(self, item: AdaptiveRetentionThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveRetentionThreshold]: ...


@dataclass
class MemoryAdaptiveRetentionThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveRetentionThreshold]
    order: list[str]

    def find(self, code: str) -> AdaptiveRetentionThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveRetentionThreshold) -> None:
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

    def list(self) -> list[AdaptiveRetentionThreshold]:
        out: list[AdaptiveRetentionThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_retention_threshold_store() -> AdaptiveRetentionThresholdStore:
    return MemoryAdaptiveRetentionThresholdStore(items={}, order=[])


@dataclass
class CachedAdaptiveRetentionThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveRetentionThresholdStore
    entries: dict[str, AdaptiveRetentionThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveRetentionThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveRetentionThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveRetentionThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveRetentionThreshold]:
        return self.inner.list()


def new_cached_adaptive_retention_threshold_store(
    inner: MemoryAdaptiveRetentionThresholdStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveRetentionThresholdStore:
    return CachedAdaptiveRetentionThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveRetentionThresholdQuery:
    """Selects adaptive retention thresholds. Empty fields match all."""

    category: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveRetentionThreshold) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveRetentionThreshold]) -> list[AdaptiveRetentionThreshold]:
        matched: list[AdaptiveRetentionThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_retention_thresholds(
    store: AdaptiveRetentionThresholdStore,
    query: AdaptiveRetentionThresholdQuery,
) -> list[AdaptiveRetentionThreshold]:
    return query.apply(store.list())


class AdaptiveRetentionThresholdAdjuster(Protocol):
    """One step of the adaptive retention threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveRetentionThreshold, value: float) -> float: ...


@dataclass
class RoundingAdaptiveRetentionThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveRetentionThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAdaptiveRetentionThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveRetentionThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveRetentionThresholdDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: AdaptiveRetentionThreshold, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class AdaptiveRetentionThresholdEngine:
    """Runs the adaptive retention threshold steps in order and keeps a trace of each."""

    steps: list[AdaptiveRetentionThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveRetentionThreshold) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveRetentionThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_retention_threshold_engine() -> AdaptiveRetentionThresholdEngine:
    return AdaptiveRetentionThresholdEngine(
        steps=[RoundingAdaptiveRetentionThresholdAdjuster(step=1.0), MinimumAdaptiveRetentionThresholdAdjuster(minimum=3.3), AdaptiveRetentionThresholdDriftOffsetAdjuster(weight=2.0)],
        trace=[],
        floor=1.5,
        ceiling=3347.7,
    )


@dataclass
class AdaptiveRetentionThresholdView:
    """How screens and exports show a adaptive retention threshold."""

    code: str
    label: str
    discount: str
    job_id: str
    drift: str
    score_text: str
    category_text: str
    row_count_text: str
    status_label: str


def to_adaptive_retention_threshold_view(item: AdaptiveRetentionThreshold) -> AdaptiveRetentionThresholdView:
    return AdaptiveRetentionThresholdView(
        code=item.code,
        label=item.label,
        discount=format(item.discount, ".2f"),
        job_id=item.job_id,
        drift=format(item.drift, ".2f"),
        score_text=format(item.score, ".2f"),
        category_text=item.category,
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_retention_threshold_views(
    items: list[AdaptiveRetentionThreshold],
) -> list[AdaptiveRetentionThresholdView]:
    views: list[AdaptiveRetentionThresholdView] = []
    for item in items:
        views.append(to_adaptive_retention_threshold_view(item))
    return views


def sum_adaptive_retention_threshold_view(view: AdaptiveRetentionThresholdView) -> float:
    parsed_discount = float(view.discount)
    parsed_drift = float(view.drift)
    parsed_score = float(view.score_text)
    return parsed_discount + parsed_drift + parsed_score


@dataclass
class AdaptiveRetentionThresholdCoordinator:
    """Moves adaptive retention thresholds through their life cycle and keeps a journal of what it did."""

    store: AdaptiveRetentionThresholdStore
    validator: AdaptiveRetentionThresholdValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveRetentionThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveRetentionThresholdStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveRetentionThresholdStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention threshold {code} not found")
        result = self.engine.evaluate(item)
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


def new_adaptive_retention_threshold_coordinator(
    store: AdaptiveRetentionThresholdStore,
    clock: Clock,
) -> AdaptiveRetentionThresholdCoordinator:
    return AdaptiveRetentionThresholdCoordinator(
        store=store,
        validator=default_adaptive_retention_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_retention_threshold_engine(),
    )


def adaptive_retention_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73309.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73309.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_retention_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
