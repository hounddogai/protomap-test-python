"""Global dead letter preferences: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.topic_audit.lenient_topic_agreement import lenient_topic_agreement_weight
from acme_data.domains.streaming.topic.topic_audit.weighted_topic_audit import WeightedTopicAudit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalDeadLetterPreferenceStatus(StrEnum):
    """Where a global dead letter preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalDeadLetterPreference:
    """The record of a global dead letter preference and its current status."""

    code: str
    name: str
    maximum: float
    archived: bool
    attempts: int
    batch_size: int
    bytes_scanned: int
    segment: str
    status: GlobalDeadLetterPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeadLetterPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeadLetterPreferenceStatus) -> bool:
        match self.status:
            case GlobalDeadLetterPreferenceStatus.PLANNED:
                return next_ == GlobalDeadLetterPreferenceStatus.IN_PROGRESS or next_ == GlobalDeadLetterPreferenceStatus.CANCELLED
            case GlobalDeadLetterPreferenceStatus.SCHEDULED:
                match next_:
                    case GlobalDeadLetterPreferenceStatus.IN_PROGRESS:
                        return True
                return False
            case GlobalDeadLetterPreferenceStatus.IN_PROGRESS:
                return next_ == GlobalDeadLetterPreferenceStatus.CANCELLED
            case GlobalDeadLetterPreferenceStatus.COMPLETED:
                return next_ == GlobalDeadLetterPreferenceStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalDeadLetterPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global dead letter preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_total(self) -> float:
        return round(float(self.attempts) - self.maximum, 2)

    def copy(self) -> GlobalDeadLetterPreference:
        return GlobalDeadLetterPreference(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            archived=self.archived,
            attempts=self.attempts,
            batch_size=self.batch_size,
            bytes_scanned=self.bytes_scanned,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_global_dead_letter_preference(code: str, name: str) -> GlobalDeadLetterPreference:
    """Starts a global dead letter preference in status planned."""
    return GlobalDeadLetterPreference(
        code=code,
        name=name,
        maximum=0.0,
        archived=False,
        attempts=0,
        batch_size=0,
        bytes_scanned=0,
        segment="",
        status=GlobalDeadLetterPreferenceStatus.PLANNED,
    )


class GlobalDeadLetterPreferenceRule(Protocol):
    """A rule a global dead letter preference must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeadLetterPreference) -> list[str]: ...


@dataclass
class GlobalDeadLetterPreferenceSegmentLengthRule:
    max_length: int

    def check(self, item: GlobalDeadLetterPreference) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeadLetterPreferenceNameLengthRule:
    max_length: int

    def check(self, item: GlobalDeadLetterPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeadLetterPreferenceMaximumRangeRule:
    min: float
    max: float

    def check(self, item: GlobalDeadLetterPreference) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalDeadLetterPreferenceValidator:
    """Runs every rule of a global dead letter preference."""

    rules: list[GlobalDeadLetterPreferenceRule]

    def validate(self, item: GlobalDeadLetterPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalDeadLetterPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeadLetterPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_dead_letter_preference_validator() -> GlobalDeadLetterPreferenceValidator:
    return GlobalDeadLetterPreferenceValidator(
        rules=[GlobalDeadLetterPreferenceSegmentLengthRule(max_length=1000), GlobalDeadLetterPreferenceNameLengthRule(max_length=64), GlobalDeadLetterPreferenceMaximumRangeRule(min=1.7, max=2648.8)],
    )


class GlobalDeadLetterPreferenceStore(Protocol):
    """Keeps global dead letter preferences by code."""

    def find(self, code: str) -> GlobalDeadLetterPreference | None: ...

    def save(self, item: GlobalDeadLetterPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDeadLetterPreference]: ...


@dataclass
class MemoryGlobalDeadLetterPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDeadLetterPreference]
    order: list[str]

    def find(self, code: str) -> GlobalDeadLetterPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDeadLetterPreference) -> None:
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

    def list(self) -> list[GlobalDeadLetterPreference]:
        out: list[GlobalDeadLetterPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_dead_letter_preference_store() -> GlobalDeadLetterPreferenceStore:
    return MemoryGlobalDeadLetterPreferenceStore(items={}, order=[])


@dataclass
class CachedGlobalDeadLetterPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDeadLetterPreferenceStore
    entries: dict[str, GlobalDeadLetterPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDeadLetterPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDeadLetterPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDeadLetterPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDeadLetterPreference]:
        return self.inner.list()


def new_cached_global_dead_letter_preference_store(
    inner: MemoryGlobalDeadLetterPreferenceStore,
    ttl: int,
    clock: Clock,
) -> GlobalDeadLetterPreferenceStore:
    return CachedGlobalDeadLetterPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDeadLetterPreferenceQuery:
    """Selects global dead letter preferences. Empty fields match all."""

    segment: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDeadLetterPreference) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDeadLetterPreference]) -> list[GlobalDeadLetterPreference]:
        matched: list[GlobalDeadLetterPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_dead_letter_preferences(
    store: GlobalDeadLetterPreferenceStore,
    query: GlobalDeadLetterPreferenceQuery,
) -> list[GlobalDeadLetterPreference]:
    return query.apply(store.list())


class GlobalDeadLetterPreferenceFactor(Protocol):
    """One step of the global dead letter preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDeadLetterPreference, value: float) -> float: ...


@dataclass
class RoundingGlobalDeadLetterPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalDeadLetterPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalDeadLetterPreferenceBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: GlobalDeadLetterPreference, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredGlobalDeadLetterPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalDeadLetterPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalDeadLetterPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalDeadLetterPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalDeadLetterPreferenceEngine:
    """Runs the global dead letter preference steps in order and keeps a trace of each."""

    steps: list[GlobalDeadLetterPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalDeadLetterPreference) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[GlobalDeadLetterPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_dead_letter_preference_engine() -> GlobalDeadLetterPreferenceEngine:
    return GlobalDeadLetterPreferenceEngine(
        steps=[RoundingGlobalDeadLetterPreferenceAdjuster(step=0.1), GlobalDeadLetterPreferenceBytesScannedOffsetAdjuster(weight=1.86), TieredGlobalDeadLetterPreferenceAdjuster(bounds=[450.0, 1459.0, 1973.0, 9259.0], rates=[1.1, 0.94, 0.91, 0.9]), MinimumGlobalDeadLetterPreferenceAdjuster(minimum=48.4)],
        trace=[],
        floor=4.9,
        ceiling=4264.6,
    )


@dataclass
class GlobalDeadLetterPreferenceView:
    """How screens and exports show a global dead letter preference."""

    code: str
    name_text: str
    maximum_text: str
    archived: str
    attempts: str
    batch_size: str
    bytes_scanned: str
    segment_text: str
    status_label: str


def to_global_dead_letter_preference_view(item: GlobalDeadLetterPreference) -> GlobalDeadLetterPreferenceView:
    return GlobalDeadLetterPreferenceView(
        code=item.code,
        name_text=truncate(item.name, 64),
        maximum_text=format(item.maximum, ".2f"),
        archived=f"{item.archived}",
        attempts=str(item.attempts),
        batch_size=str(item.batch_size),
        bytes_scanned=str(item.bytes_scanned),
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_global_dead_letter_preference_views(
    items: list[GlobalDeadLetterPreference],
) -> list[GlobalDeadLetterPreferenceView]:
    views: list[GlobalDeadLetterPreferenceView] = []
    for item in items:
        views.append(to_global_dead_letter_preference_view(item))
    return views


def sum_global_dead_letter_preference_view(view: GlobalDeadLetterPreferenceView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_attempts = int(view.attempts)
    parsed_batch_size = int(view.batch_size)
    return parsed_maximum + float(parsed_attempts) + float(parsed_batch_size)


def classify_global_dead_letter_preference(score: float) -> str:
    """Names the band a global dead letter preference score falls in."""
    if score < 25.3:
        return "watch"
    if score < 42.4:
        return "low"
    if score < 59.5:
        return "critical"
    if score < 67.5:
        return "elevated"
    return "high"


def probe_global_dead_letter_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-dead-letter-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def global_dead_letter_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_weighted_topic_audits_for_preference(items: list[WeightedTopicAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_global_dead_letter_preferences_from_audit(
    items: list[WeightedTopicAudit],
) -> list[GlobalDeadLetterPreference]:
    out: list[GlobalDeadLetterPreference] = []
    for item in items:
        derived = new_global_dead_letter_preference(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_global_dead_letter_preference(item: GlobalDeadLetterPreference) -> float:
    return lenient_topic_agreement_weight(6, True)
