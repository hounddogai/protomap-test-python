"""Global classification segments: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.group.global_tag_policy_group import (
    GlobalTagPolicyGroup,
    normalize_global_tag_policy_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalClassificationSegmentStatus(StrEnum):
    """Where a global classification segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalClassificationSegment:
    """The record of a global classification segment and its current status."""

    code: str
    label: str
    sample_rate: float
    segment: str
    minimum: float
    summary: str
    rate: float
    maximum: float
    expires_at: int
    status: GlobalClassificationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalClassificationSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalClassificationSegmentStatus) -> bool:
        match self.status:
            case GlobalClassificationSegmentStatus.CREATED:
                return next_ == GlobalClassificationSegmentStatus.VALIDATED
            case GlobalClassificationSegmentStatus.VALIDATED:
                match next_:
                    case GlobalClassificationSegmentStatus.RETIRED:
                        return True
                return False
            case GlobalClassificationSegmentStatus.PUBLISHED:
                return next_ == GlobalClassificationSegmentStatus.RETIRED
        return False

    def move_to(self, next_: GlobalClassificationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global classification segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_volume(self) -> float:
        return round(self.sample_rate - self.rate, 2)

    def copy(self) -> GlobalClassificationSegment:
        return GlobalClassificationSegment(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            segment=self.segment,
            minimum=self.minimum,
            summary=self.summary,
            rate=self.rate,
            maximum=self.maximum,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_global_classification_segment(code: str, label: str) -> GlobalClassificationSegment:
    """Starts a global classification segment in status created."""
    return GlobalClassificationSegment(
        code=code,
        label=label,
        sample_rate=0.0,
        segment="",
        minimum=0.0,
        summary="",
        rate=0.0,
        maximum=0.0,
        expires_at=0,
        status=GlobalClassificationSegmentStatus.CREATED,
    )


class GlobalClassificationSegmentRule(Protocol):
    """A rule a global classification segment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalClassificationSegment) -> list[str]: ...


@dataclass
class GlobalClassificationSegmentRequiredSummaryRule:
    message: str

    def check(self, item: GlobalClassificationSegment) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalClassificationSegmentLabelLengthRule:
    max_length: int

    def check(self, item: GlobalClassificationSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalClassificationSegmentSegmentLengthRule:
    max_length: int

    def check(self, item: GlobalClassificationSegment) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalClassificationSegmentRequiredSegmentRule:
    message: str

    def check(self, item: GlobalClassificationSegment) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalClassificationSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalClassificationSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class GlobalClassificationSegmentValidator:
    """Runs every rule of a global classification segment."""

    rules: list[GlobalClassificationSegmentRule]

    def validate(self, item: GlobalClassificationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalClassificationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalClassificationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_classification_segment_validator() -> GlobalClassificationSegmentValidator:
    return GlobalClassificationSegmentValidator(
        rules=[GlobalClassificationSegmentRequiredSummaryRule(message="global classification segment needs a value"), GlobalClassificationSegmentLabelLengthRule(max_length=64), GlobalClassificationSegmentSegmentLengthRule(max_length=80), GlobalClassificationSegmentRequiredSegmentRule(message="global classification segment needs an entry"), GlobalClassificationSegmentAllowedCodeRule(allowed=["seasonal", "weighted"])],
    )


class GlobalClassificationSegmentStore(Protocol):
    """Keeps global classification segments by code."""

    def find(self, code: str) -> GlobalClassificationSegment | None: ...

    def save(self, item: GlobalClassificationSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalClassificationSegment]: ...


@dataclass
class MemoryGlobalClassificationSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalClassificationSegment]
    order: list[str]

    def find(self, code: str) -> GlobalClassificationSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalClassificationSegment) -> None:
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

    def list(self) -> list[GlobalClassificationSegment]:
        out: list[GlobalClassificationSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_classification_segment_store() -> GlobalClassificationSegmentStore:
    return MemoryGlobalClassificationSegmentStore(items={}, order=[])


@dataclass
class CachedGlobalClassificationSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalClassificationSegmentStore
    entries: dict[str, GlobalClassificationSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalClassificationSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalClassificationSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalClassificationSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalClassificationSegment]:
        return self.inner.list()


def new_cached_global_classification_segment_store(
    inner: MemoryGlobalClassificationSegmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalClassificationSegmentStore:
    return CachedGlobalClassificationSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalClassificationSegmentQuery:
    """Selects global classification segments. Empty fields match all."""

    segment: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalClassificationSegment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalClassificationSegment]) -> list[GlobalClassificationSegment]:
        matched: list[GlobalClassificationSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_classification_segments(
    store: GlobalClassificationSegmentStore,
    query: GlobalClassificationSegmentQuery,
) -> list[GlobalClassificationSegment]:
    return query.apply(store.list())


class GlobalClassificationSegmentAdjuster(Protocol):
    """One step of the global classification segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalClassificationSegment, value: float) -> float: ...


@dataclass
class MinimumGlobalClassificationSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalClassificationSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalClassificationSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalClassificationSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalClassificationSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalClassificationSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGlobalClassificationSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalClassificationSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalClassificationSegmentEngine:
    """Runs the global classification segment steps in order and keeps a trace of each."""

    steps: list[GlobalClassificationSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalClassificationSegment) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[GlobalClassificationSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_classification_segment_engine() -> GlobalClassificationSegmentEngine:
    return GlobalClassificationSegmentEngine(
        steps=[MinimumGlobalClassificationSegmentAdjuster(minimum=17.3), CapGlobalClassificationSegmentAdjuster(cap=932.0), TieredGlobalClassificationSegmentAdjuster(bounds=[1717.0, 6854.0], rates=[1.13, 0.94]), PercentGlobalClassificationSegmentAdjuster(percent=-15.3)],
        trace=[],
        floor=3.4,
        ceiling=58299.4,
    )


@dataclass
class GlobalClassificationSegmentWorkflow:
    """Moves global classification segments through their life cycle and keeps a journal of what it did."""

    store: GlobalClassificationSegmentStore
    validator: GlobalClassificationSegmentValidator
    clock: Clock
    journal: list[str]
    engine: GlobalClassificationSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalClassificationSegmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalClassificationSegmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification segment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_classification_segment_workflow(
    store: GlobalClassificationSegmentStore,
    clock: Clock,
) -> GlobalClassificationSegmentWorkflow:
    return GlobalClassificationSegmentWorkflow(
        store=store,
        validator=default_global_classification_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_global_classification_segment_engine(),
    )


def global_classification_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_classification_segment(score: float) -> str:
    """Names the band a global classification segment score falls in."""
    if score < 2.0:
        return "high"
    if score < 13.1:
        return "low"
    if score < 36.7:
        return "watch"
    if score < 82.8:
        return "elevated"
    return "medium"


def probe_global_classification_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-classification-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_tag_policy_groups_for_segment(items: list[GlobalTagPolicyGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_global_classification_segments_from_group(
    items: list[GlobalTagPolicyGroup],
) -> list[GlobalClassificationSegment]:
    out: list[GlobalClassificationSegment] = []
    for item in items:
        derived = new_global_classification_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_global_classification_segment(item: GlobalClassificationSegment) -> str:
    return normalize_global_tag_policy_group_code(item.code)
