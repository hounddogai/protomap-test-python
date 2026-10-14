"""Batched expectation preferences: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedExpectationPreferenceStatus(StrEnum):
    """Where a batched expectation preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedExpectationPreference:
    """The record of a batched expectation preference and its current status."""

    code: str
    label: str
    rate: float
    title: str
    summary: str
    revision: int
    owner_team: str
    reviewer: str
    status: BatchedExpectationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExpectationPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedExpectationPreferenceStatus) -> bool:
        match self.status:
            case BatchedExpectationPreferenceStatus.CREATED:
                match next_:
                    case BatchedExpectationPreferenceStatus.PUBLISHED | BatchedExpectationPreferenceStatus.RETIRED:
                        return True
                return False
            case BatchedExpectationPreferenceStatus.VALIDATED:
                match next_:
                    case BatchedExpectationPreferenceStatus.PUBLISHED | BatchedExpectationPreferenceStatus.RETIRED:
                        return True
                return False
            case BatchedExpectationPreferenceStatus.PUBLISHED:
                return next_ == BatchedExpectationPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: BatchedExpectationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched expectation preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_value(self) -> float:
        return round(float(self.revision) - self.rate, 2)

    def copy(self) -> BatchedExpectationPreference:
        return BatchedExpectationPreference(
            code=self.code,
            label=self.label,
            rate=self.rate,
            title=self.title,
            summary=self.summary,
            revision=self.revision,
            owner_team=self.owner_team,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_expectation_preference(code: str, label: str) -> BatchedExpectationPreference:
    """Starts a batched expectation preference in status created."""
    return BatchedExpectationPreference(
        code=code,
        label=label,
        rate=0.0,
        title="",
        summary="",
        revision=0,
        owner_team="",
        reviewer="",
        status=BatchedExpectationPreferenceStatus.CREATED,
    )


class BatchedExpectationPreferenceRule(Protocol):
    """A rule a batched expectation preference must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExpectationPreference) -> list[str]: ...


@dataclass
class BatchedExpectationPreferenceRevisionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedExpectationPreference) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedExpectationPreferenceRequiredSummaryRule:
    message: str

    def check(self, item: BatchedExpectationPreference) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExpectationPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: BatchedExpectationPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExpectationPreferenceValidator:
    """Runs every rule of a batched expectation preference."""

    rules: list[BatchedExpectationPreferenceRule]

    def validate(self, item: BatchedExpectationPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedExpectationPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExpectationPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_expectation_preference_validator() -> BatchedExpectationPreferenceValidator:
    return BatchedExpectationPreferenceValidator(
        rules=[BatchedExpectationPreferenceRevisionRangeRule(min=255, max=3600), BatchedExpectationPreferenceRequiredSummaryRule(message="batched expectation preference needs this field"), BatchedExpectationPreferenceCodeLengthRule(max_length=32)],
    )


class BatchedExpectationPreferenceStore(Protocol):
    """Keeps batched expectation preferences by code."""

    def find(self, code: str) -> BatchedExpectationPreference | None: ...

    def save(self, item: BatchedExpectationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExpectationPreference]: ...


@dataclass
class MemoryBatchedExpectationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExpectationPreference]
    order: list[str]

    def find(self, code: str) -> BatchedExpectationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExpectationPreference) -> None:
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

    def list(self) -> list[BatchedExpectationPreference]:
        out: list[BatchedExpectationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_expectation_preference_store() -> BatchedExpectationPreferenceStore:
    return MemoryBatchedExpectationPreferenceStore(items={}, order=[])


@dataclass
class CachedBatchedExpectationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExpectationPreferenceStore
    entries: dict[str, BatchedExpectationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExpectationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExpectationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExpectationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExpectationPreference]:
        return self.inner.list()


def new_cached_batched_expectation_preference_store(
    inner: MemoryBatchedExpectationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> BatchedExpectationPreferenceStore:
    return CachedBatchedExpectationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExpectationPreferenceQuery:
    """Selects batched expectation preferences. Empty fields match all."""

    owner_team: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExpectationPreference) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExpectationPreference]) -> list[BatchedExpectationPreference]:
        matched: list[BatchedExpectationPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_expectation_preferences(
    store: BatchedExpectationPreferenceStore,
    query: BatchedExpectationPreferenceQuery,
) -> list[BatchedExpectationPreference]:
    return query.apply(store.list())


class BatchedExpectationPreferenceModifier(Protocol):
    """One step of the batched expectation preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExpectationPreference, value: float) -> float: ...


@dataclass
class CapBatchedExpectationPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedExpectationPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedExpectationPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedExpectationPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedExpectationPreferenceRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: BatchedExpectationPreference, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class MinimumBatchedExpectationPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedExpectationPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBatchedExpectationPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedExpectationPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedExpectationPreferenceEngine:
    """Runs the batched expectation preference steps in order and keeps a trace of each."""

    steps: list[BatchedExpectationPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedExpectationPreference) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedExpectationPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_expectation_preference_engine(flags: Registry) -> BatchedExpectationPreferenceEngine:
    return BatchedExpectationPreferenceEngine(
        steps=[CapBatchedExpectationPreferenceAdjuster(cap=8017.0), FlaggedBatchedExpectationPreferenceAdjuster(flags=flags, flag="batched-expectation-preference-regional", percent=-0.7), BatchedExpectationPreferenceRevisionOffsetAdjuster(weight=1.89), MinimumBatchedExpectationPreferenceAdjuster(minimum=43.9), TieredBatchedExpectationPreferenceAdjuster(bounds=[376.0, 6963.0], rates=[0.97, 1.12])],
        trace=[],
        floor=4.9,
        ceiling=21028.2,
    )


@dataclass
class BatchedExpectationPreferenceView:
    """How screens and exports show a batched expectation preference."""

    code_text: str
    label_text: str
    rate_text: str
    title: str
    summary: str
    revision: str
    owner_team_text: str
    reviewer: str
    status_label: str


def to_batched_expectation_preference_view(item: BatchedExpectationPreference) -> BatchedExpectationPreferenceView:
    return BatchedExpectationPreferenceView(
        code_text=truncate(item.code, 64),
        label_text=item.label,
        rate_text=format(item.rate, ".2f"),
        title=item.title,
        summary=item.summary,
        revision=str(item.revision),
        owner_team_text=item.owner_team,
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_batched_expectation_preference_views(
    items: list[BatchedExpectationPreference],
) -> list[BatchedExpectationPreferenceView]:
    views: list[BatchedExpectationPreferenceView] = []
    for item in items:
        views.append(to_batched_expectation_preference_view(item))
    return views


def sum_batched_expectation_preference_view(view: BatchedExpectationPreferenceView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_revision = int(view.revision)
    return parsed_rate + float(parsed_revision)


@dataclass
class BatchedExpectationPreferenceCoordinator:
    """Moves batched expectation preferences through their life cycle and keeps a journal of what it did."""

    store: BatchedExpectationPreferenceStore
    validator: BatchedExpectationPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: BatchedExpectationPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched expectation preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedExpectationPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched expectation preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedExpectationPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched expectation preference {code} not found")
        result = self.engine.evaluate(item)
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


def new_batched_expectation_preference_coordinator(
    store: BatchedExpectationPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> BatchedExpectationPreferenceCoordinator:
    return BatchedExpectationPreferenceCoordinator(
        store=store,
        validator=default_batched_expectation_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_expectation_preference_engine(flags),
    )


def classify_batched_expectation_preference(score: float) -> str:
    """Names the band a batched expectation preference score falls in."""
    if score < 79.7:
        return "elevated"
    if score < 90.4:
        return "medium"
    return "critical"


def probe_batched_expectation_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-expectation-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_expectation_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_expectation_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
