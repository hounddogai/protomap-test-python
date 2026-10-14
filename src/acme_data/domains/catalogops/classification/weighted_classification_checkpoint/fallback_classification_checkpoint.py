"""Fallback classification checkpoints: the record, its validation rules, stores, calculation, views, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.domain_cycle.legacy_domain_summary import (
    normalize_legacy_domain_summary_code,
)
from acme_data.domains.catalogops.domain.domain_cycle.strict_domain_cycle import StrictDomainCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class FallbackClassificationCheckpointStatus(StrEnum):
    """Where a fallback classification checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackClassificationCheckpoint:
    """A fallback classification checkpoint as the classification team keeps it."""

    code: str
    title: str
    model_id: str
    timezone: str
    window_days: int
    category: str
    freshness_hours: int
    duration_minutes: int
    ends_at: int
    partition: str
    attributes: dict[str, str]
    status: FallbackClassificationCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackClassificationCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackClassificationCheckpointStatus) -> bool:
        match self.status:
            case FallbackClassificationCheckpointStatus.PROPOSED:
                return next_ == FallbackClassificationCheckpointStatus.WITHDRAWN
            case FallbackClassificationCheckpointStatus.APPROVED:
                match next_:
                    case FallbackClassificationCheckpointStatus.REJECTED | FallbackClassificationCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case FallbackClassificationCheckpointStatus.REJECTED:
                return next_ == FallbackClassificationCheckpointStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackClassificationCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback classification checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.ends_at) * float(self.window_days), 2)

    def copy(self) -> FallbackClassificationCheckpoint:
        return FallbackClassificationCheckpoint(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            timezone=self.timezone,
            window_days=self.window_days,
            category=self.category,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            ends_at=self.ends_at,
            partition=self.partition,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_classification_checkpoint(code: str, title: str) -> FallbackClassificationCheckpoint:
    """Starts a fallback classification checkpoint in status proposed."""
    return FallbackClassificationCheckpoint(
        code=code,
        title=title,
        model_id="",
        timezone="",
        window_days=0,
        category="",
        freshness_hours=0,
        duration_minutes=0,
        ends_at=0,
        partition="",
        attributes={},
        status=FallbackClassificationCheckpointStatus.PROPOSED,
    )


class FallbackClassificationCheckpointRule(Protocol):
    """A rule a fallback classification checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: FallbackClassificationCheckpoint) -> list[str]: ...


@dataclass
class FallbackClassificationCheckpointRequiredCodeRule:
    message: str

    def check(self, item: FallbackClassificationCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackClassificationCheckpointDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackClassificationCheckpoint) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class FallbackClassificationCheckpointEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackClassificationCheckpoint) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class FallbackClassificationCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: FallbackClassificationCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackClassificationCheckpointRequiredModelIdRule:
    message: str

    def check(self, item: FallbackClassificationCheckpoint) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackClassificationCheckpointValidator:
    """Runs every rule of a fallback classification checkpoint."""

    rules: list[FallbackClassificationCheckpointRule]

    def validate(self, item: FallbackClassificationCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackClassificationCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackClassificationCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_classification_checkpoint_validator() -> FallbackClassificationCheckpointValidator:
    return FallbackClassificationCheckpointValidator(
        rules=[FallbackClassificationCheckpointRequiredCodeRule(message="fallback classification checkpoint needs a value"), FallbackClassificationCheckpointDurationMinutesRangeRule(min=16, max=64), FallbackClassificationCheckpointEndsAtRangeRule(min=120, max=3600), FallbackClassificationCheckpointTitleLengthRule(max_length=255), FallbackClassificationCheckpointRequiredModelIdRule(message="fallback classification checkpoint needs a value")],
    )


class FallbackClassificationCheckpointStore(Protocol):
    """Keeps fallback classification checkpoints by code."""

    def find(self, code: str) -> FallbackClassificationCheckpoint | None: ...

    def save(self, item: FallbackClassificationCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackClassificationCheckpoint]: ...


@dataclass
class MemoryFallbackClassificationCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackClassificationCheckpoint]
    order: list[str]

    def find(self, code: str) -> FallbackClassificationCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackClassificationCheckpoint) -> None:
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

    def list(self) -> list[FallbackClassificationCheckpoint]:
        out: list[FallbackClassificationCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_classification_checkpoint_store() -> FallbackClassificationCheckpointStore:
    return MemoryFallbackClassificationCheckpointStore(items={}, order=[])


@dataclass
class CachedFallbackClassificationCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackClassificationCheckpointStore
    entries: dict[str, FallbackClassificationCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackClassificationCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackClassificationCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackClassificationCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackClassificationCheckpoint]:
        return self.inner.list()


def new_cached_fallback_classification_checkpoint_store(
    inner: MemoryFallbackClassificationCheckpointStore,
    ttl: int,
    clock: Clock,
) -> FallbackClassificationCheckpointStore:
    return CachedFallbackClassificationCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackClassificationCheckpointQuery:
    """Selects fallback classification checkpoints. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackClassificationCheckpoint) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackClassificationCheckpoint]) -> list[FallbackClassificationCheckpoint]:
        matched: list[FallbackClassificationCheckpoint] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_classification_checkpoints(
    store: FallbackClassificationCheckpointStore,
    query: FallbackClassificationCheckpointQuery,
) -> list[FallbackClassificationCheckpoint]:
    return query.apply(store.list())


class FallbackClassificationCheckpointAdjuster(Protocol):
    """One step of the fallback classification checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackClassificationCheckpoint, value: float) -> float: ...


@dataclass
class CapFallbackClassificationCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackClassificationCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackClassificationCheckpointDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: FallbackClassificationCheckpoint, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumFallbackClassificationCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackClassificationCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentFallbackClassificationCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackClassificationCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackClassificationCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackClassificationCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackClassificationCheckpointEngine:
    """Runs the fallback classification checkpoint steps in order and keeps a trace of each."""

    steps: list[FallbackClassificationCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackClassificationCheckpoint) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[FallbackClassificationCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_classification_checkpoint_engine() -> FallbackClassificationCheckpointEngine:
    return FallbackClassificationCheckpointEngine(
        steps=[CapFallbackClassificationCheckpointAdjuster(cap=33023.0), FallbackClassificationCheckpointDurationMinutesOffsetAdjuster(weight=1.95), MinimumFallbackClassificationCheckpointAdjuster(minimum=37.4), PercentFallbackClassificationCheckpointAdjuster(percent=16.1), RoundingFallbackClassificationCheckpointAdjuster(step=5.0)],
        trace=[],
        floor=3.5,
        ceiling=15798.7,
    )


@dataclass
class FallbackClassificationCheckpointView:
    """How screens and exports show a fallback classification checkpoint."""

    code_text: str
    title: str
    model_id: str
    timezone: str
    window_days: str
    category_text: str
    freshness_hours_text: str
    duration_minutes_text: str
    ends_at: str
    partition: str
    status_label: str


def to_fallback_classification_checkpoint_view(
    item: FallbackClassificationCheckpoint,
) -> FallbackClassificationCheckpointView:
    return FallbackClassificationCheckpointView(
        code_text=truncate(item.code, 80),
        title=item.title,
        model_id=item.model_id,
        timezone=item.timezone,
        window_days=str(item.window_days),
        category_text=truncate(item.category, 64),
        freshness_hours_text=str(item.freshness_hours),
        duration_minutes_text=str(item.duration_minutes),
        ends_at=str(item.ends_at),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_classification_checkpoint_views(
    items: list[FallbackClassificationCheckpoint],
) -> list[FallbackClassificationCheckpointView]:
    views: list[FallbackClassificationCheckpointView] = []
    for item in items:
        views.append(to_fallback_classification_checkpoint_view(item))
    return views


def sum_fallback_classification_checkpoint_view(view: FallbackClassificationCheckpointView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_window_days) + float(parsed_freshness_hours) + float(parsed_duration_minutes)


@dataclass
class FallbackClassificationCheckpointWorkflow:
    """Moves fallback classification checkpoints through their life cycle and keeps a journal of what it did."""

    store: FallbackClassificationCheckpointStore
    validator: FallbackClassificationCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: FallbackClassificationCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback classification checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackClassificationCheckpointStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback classification checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackClassificationCheckpointStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback classification checkpoint {code} not found")
        result = self.engine.run(item)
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


def new_fallback_classification_checkpoint_workflow(
    store: FallbackClassificationCheckpointStore,
    clock: Clock,
) -> FallbackClassificationCheckpointWorkflow:
    return FallbackClassificationCheckpointWorkflow(
        store=store,
        validator=default_fallback_classification_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_classification_checkpoint_engine(),
    )


def classify_fallback_classification_checkpoint(score: float) -> str:
    """Names the band a fallback classification checkpoint score falls in."""
    if score < 31.0:
        return "watch"
    if score < 56.4:
        return "minimal"
    return "low"


def fallback_classification_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def fallback_classification_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_strict_domain_cycles_for_checkpoint(items: list[StrictDomainCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_classification_checkpoints_from_cycle(
    items: list[StrictDomainCycle],
) -> list[FallbackClassificationCheckpoint]:
    out: list[FallbackClassificationCheckpoint] = []
    for item in items:
        derived = new_fallback_classification_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_fallback_classification_checkpoint(item: FallbackClassificationCheckpoint) -> str:
    return normalize_legacy_domain_summary_code(item.code)
