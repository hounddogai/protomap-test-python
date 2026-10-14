"""Quarantine estimates: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QuarantineEstimateStatus(StrEnum):
    """Where a quarantine estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QuarantineEstimate:
    """A quarantine estimate. Its code is unique within a tenant."""

    code: str
    title: str
    updated_at: int
    threshold: float
    ceiling: float
    sequence: int
    feature_name: str
    starts_at: int
    visible: bool
    status: QuarantineEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QuarantineEstimateStatus) -> bool:
        match self.status:
            case QuarantineEstimateStatus.PLANNED:
                match next_:
                    case QuarantineEstimateStatus.SCHEDULED:
                        return True
                return False
            case QuarantineEstimateStatus.SCHEDULED:
                return next_ == QuarantineEstimateStatus.IN_PROGRESS or next_ == QuarantineEstimateStatus.COMPLETED
            case QuarantineEstimateStatus.IN_PROGRESS:
                match next_:
                    case QuarantineEstimateStatus.COMPLETED | QuarantineEstimateStatus.CANCELLED:
                        return True
                return False
            case QuarantineEstimateStatus.COMPLETED:
                return next_ == QuarantineEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: QuarantineEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_load(self) -> float:
        return round(self.ceiling + float(self.sequence), 2)

    def copy(self) -> QuarantineEstimate:
        return QuarantineEstimate(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            threshold=self.threshold,
            ceiling=self.ceiling,
            sequence=self.sequence,
            feature_name=self.feature_name,
            starts_at=self.starts_at,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_estimate(code: str, title: str) -> QuarantineEstimate:
    """Starts a quarantine estimate in status planned."""
    return QuarantineEstimate(
        code=code,
        title=title,
        updated_at=0,
        threshold=0.0,
        ceiling=0.0,
        sequence=0,
        feature_name="",
        starts_at=0,
        visible=False,
        status=QuarantineEstimateStatus.PLANNED,
    )


class QuarantineEstimateRule(Protocol):
    """A rule a quarantine estimate must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineEstimate) -> list[str]: ...


@dataclass
class QuarantineEstimateThresholdRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineEstimate) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineEstimateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineEstimate) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class QuarantineEstimateCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineEstimateFeatureNameLengthRule:
    max_length: int

    def check(self, item: QuarantineEstimate) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineEstimateSequenceRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineEstimate) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineEstimateValidator:
    """Runs every rule of a quarantine estimate."""

    rules: list[QuarantineEstimateRule]

    def validate(self, item: QuarantineEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_estimate_validator() -> QuarantineEstimateValidator:
    return QuarantineEstimateValidator(
        rules=[QuarantineEstimateThresholdRangeRule(min=8.1, max=954.6), QuarantineEstimateUpdatedAtRangeRule(min=80, max=255), QuarantineEstimateCodeLengthRule(max_length=3600), QuarantineEstimateFeatureNameLengthRule(max_length=1000), QuarantineEstimateSequenceRangeRule(min=16, max=1000)],
    )


class QuarantineEstimateStore(Protocol):
    """Keeps quarantine estimates by code."""

    def find(self, code: str) -> QuarantineEstimate | None: ...

    def save(self, item: QuarantineEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineEstimate]: ...


@dataclass
class MemoryQuarantineEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineEstimate]
    order: list[str]

    def find(self, code: str) -> QuarantineEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineEstimate) -> None:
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

    def list(self) -> list[QuarantineEstimate]:
        out: list[QuarantineEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_estimate_store() -> QuarantineEstimateStore:
    return MemoryQuarantineEstimateStore(items={}, order=[])


@dataclass
class CachedQuarantineEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineEstimateStore
    entries: dict[str, QuarantineEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineEstimate]:
        return self.inner.list()


def new_cached_quarantine_estimate_store(
    inner: MemoryQuarantineEstimateStore,
    ttl: int,
    clock: Clock,
) -> QuarantineEstimateStore:
    return CachedQuarantineEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QuarantineEstimateQuery:
    """Selects quarantine estimates. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineEstimate]) -> list[QuarantineEstimate]:
        matched: list[QuarantineEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_estimates(
    store: QuarantineEstimateStore,
    query: QuarantineEstimateQuery,
) -> list[QuarantineEstimate]:
    return query.apply(store.list())


class QuarantineEstimateStep(Protocol):
    """One step of the quarantine estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineEstimate, value: float) -> float: ...


@dataclass
class CapQuarantineEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentQuarantineEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQuarantineEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QuarantineEstimateEngine:
    """Runs the quarantine estimate steps in order and keeps a trace of each."""

    steps: list[QuarantineEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QuarantineEstimate) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_quarantine_estimate_engine() -> QuarantineEstimateEngine:
    return QuarantineEstimateEngine(
        steps=[CapQuarantineEstimateAdjuster(cap=34926.0), PercentQuarantineEstimateAdjuster(percent=-24.4), RoundingQuarantineEstimateAdjuster(step=1.0)],
        trace=[],
        floor=2.8,
        ceiling=93898.4,
    )


@dataclass
class QuarantineEstimateView:
    """How screens and exports show a quarantine estimate."""

    code_text: str
    title: str
    updated_at_text: str
    threshold: str
    ceiling_text: str
    sequence_text: str
    feature_name_text: str
    starts_at: str
    visible: str
    status_label: str


def to_quarantine_estimate_view(item: QuarantineEstimate) -> QuarantineEstimateView:
    return QuarantineEstimateView(
        code_text=item.code,
        title=item.title,
        updated_at_text=str(item.updated_at),
        threshold=format(item.threshold, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        sequence_text=str(item.sequence),
        feature_name_text=item.feature_name,
        starts_at=str(item.starts_at),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_estimate_views(items: list[QuarantineEstimate]) -> list[QuarantineEstimateView]:
    views: list[QuarantineEstimateView] = []
    for item in items:
        views.append(to_quarantine_estimate_view(item))
    return views


def sum_quarantine_estimate_view(view: QuarantineEstimateView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_threshold = float(view.threshold)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_updated_at) + parsed_threshold + parsed_ceiling


@dataclass
class QuarantineEstimateManager:
    """Moves quarantine estimates through their life cycle and keeps a journal of what it did."""

    store: QuarantineEstimateStore
    validator: QuarantineEstimateValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineEstimateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineEstimateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine estimate {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_quarantine_estimate_manager(store: QuarantineEstimateStore, clock: Clock) -> QuarantineEstimateManager:
    return QuarantineEstimateManager(
        store=store,
        validator=default_quarantine_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_estimate_engine(),
    )


def quarantine_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27130.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27130.0:
            break
        spent += amount
        accepted += 1
    return accepted


def quarantine_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_quarantine_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
