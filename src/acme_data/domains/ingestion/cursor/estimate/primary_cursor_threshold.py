"""Primary cursor thresholds: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.global_mapping_budget.fallback_mapping_metric import (
    FallbackMappingMetric,
    classify_fallback_mapping_metric,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryCursorThresholdStatus(StrEnum):
    """Where a primary cursor threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryCursorThreshold:
    """A primary cursor threshold. Its code is unique within a tenant."""

    code: str
    title: str
    column: str
    expires_at: int
    category: str
    accuracy: float
    segment: str
    status: PrimaryCursorThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCursorThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCursorThresholdStatus) -> bool:
        match self.status:
            case PrimaryCursorThresholdStatus.OPEN:
                return next_ == PrimaryCursorThresholdStatus.IN_REVIEW or next_ == PrimaryCursorThresholdStatus.REOPENED
            case PrimaryCursorThresholdStatus.IN_REVIEW:
                match next_:
                    case PrimaryCursorThresholdStatus.RESOLVED:
                        return True
                return False
            case PrimaryCursorThresholdStatus.RESOLVED:
                match next_:
                    case PrimaryCursorThresholdStatus.REOPENED | PrimaryCursorThresholdStatus.ARCHIVED:
                        return True
                return False
            case PrimaryCursorThresholdStatus.REOPENED:
                match next_:
                    case PrimaryCursorThresholdStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCursorThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cursor threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_value(self) -> float:
        return round(self.accuracy * float(self.expires_at), 2)

    def copy(self) -> PrimaryCursorThreshold:
        return PrimaryCursorThreshold(
            code=self.code,
            title=self.title,
            column=self.column,
            expires_at=self.expires_at,
            category=self.category,
            accuracy=self.accuracy,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_cursor_threshold(code: str, title: str) -> PrimaryCursorThreshold:
    """Starts a primary cursor threshold in status open."""
    return PrimaryCursorThreshold(
        code=code,
        title=title,
        column="",
        expires_at=0,
        category="",
        accuracy=0.0,
        segment="",
        status=PrimaryCursorThresholdStatus.OPEN,
    )


class PrimaryCursorThresholdRule(Protocol):
    """A rule a primary cursor threshold must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCursorThreshold) -> list[str]: ...


@dataclass
class PrimaryCursorThresholdExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCursorThreshold) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCursorThresholdColumnLengthRule:
    max_length: int

    def check(self, item: PrimaryCursorThreshold) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCursorThresholdAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCursorThreshold) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCursorThresholdTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryCursorThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCursorThresholdCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryCursorThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryCursorThresholdValidator:
    """Runs every rule of a primary cursor threshold."""

    rules: list[PrimaryCursorThresholdRule]

    def validate(self, item: PrimaryCursorThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCursorThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCursorThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cursor_threshold_validator() -> PrimaryCursorThresholdValidator:
    return PrimaryCursorThresholdValidator(
        rules=[PrimaryCursorThresholdExpiresAtRangeRule(min=16, max=120), PrimaryCursorThresholdColumnLengthRule(max_length=16), PrimaryCursorThresholdAccuracyRangeRule(min=3.2, max=3329.4), PrimaryCursorThresholdTitleLengthRule(max_length=32), PrimaryCursorThresholdCodePrefixRule(prefix="X")],
    )


class PrimaryCursorThresholdStore(Protocol):
    """Keeps primary cursor thresholds by code."""

    def find(self, code: str) -> PrimaryCursorThreshold | None: ...

    def save(self, item: PrimaryCursorThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCursorThreshold]: ...


@dataclass
class MemoryPrimaryCursorThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCursorThreshold]
    order: list[str]

    def find(self, code: str) -> PrimaryCursorThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCursorThreshold) -> None:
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

    def list(self) -> list[PrimaryCursorThreshold]:
        out: list[PrimaryCursorThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_cursor_threshold_store() -> PrimaryCursorThresholdStore:
    return MemoryPrimaryCursorThresholdStore(items={}, order=[])


@dataclass
class CachedPrimaryCursorThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCursorThresholdStore
    entries: dict[str, PrimaryCursorThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCursorThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCursorThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCursorThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCursorThreshold]:
        return self.inner.list()


def new_cached_primary_cursor_threshold_store(
    inner: MemoryPrimaryCursorThresholdStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCursorThresholdStore:
    return CachedPrimaryCursorThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCursorThresholdQuery:
    """Selects primary cursor thresholds. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCursorThreshold) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCursorThreshold]) -> list[PrimaryCursorThreshold]:
        matched: list[PrimaryCursorThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_cursor_thresholds(
    store: PrimaryCursorThresholdStore,
    query: PrimaryCursorThresholdQuery,
) -> list[PrimaryCursorThreshold]:
    return query.apply(store.list())


class PrimaryCursorThresholdFactor(Protocol):
    """One step of the primary cursor threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCursorThreshold, value: float) -> float: ...


@dataclass
class FlaggedPrimaryCursorThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryCursorThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryCursorThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryCursorThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryPrimaryCursorThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PrimaryCursorThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryCursorThresholdExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: PrimaryCursorThreshold, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CapPrimaryCursorThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryCursorThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryCursorThresholdEngine:
    """Runs the primary cursor threshold steps in order and keeps a trace of each."""

    steps: list[PrimaryCursorThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryCursorThreshold) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryCursorThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_cursor_threshold_engine(flags: Registry) -> PrimaryCursorThresholdEngine:
    return PrimaryCursorThresholdEngine(
        steps=[FlaggedPrimaryCursorThresholdAdjuster(flags=flags, flag="primary-cursor-threshold-lenient", percent=-9.2), MinimumPrimaryCursorThresholdAdjuster(minimum=11.4), CategoryPrimaryCursorThresholdAdjuster(factors={"central": 0.84, "online": 1.38}), PrimaryCursorThresholdExpiresAtOffsetAdjuster(weight=0.27), CapPrimaryCursorThresholdAdjuster(cap=39272.0)],
        trace=[],
        floor=0.9,
        ceiling=92032.4,
    )


@dataclass
class PrimaryCursorThresholdView:
    """How screens and exports show a primary cursor threshold."""

    code_text: str
    title: str
    column: str
    expires_at: str
    category: str
    accuracy: str
    segment: str
    status_label: str


def to_primary_cursor_threshold_view(item: PrimaryCursorThreshold) -> PrimaryCursorThresholdView:
    return PrimaryCursorThresholdView(
        code_text=truncate(item.code, 80),
        title=item.title,
        column=item.column,
        expires_at=str(item.expires_at),
        category=truncate(item.category, 80),
        accuracy=format(item.accuracy, ".2f"),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_primary_cursor_threshold_views(items: list[PrimaryCursorThreshold]) -> list[PrimaryCursorThresholdView]:
    views: list[PrimaryCursorThresholdView] = []
    for item in items:
        views.append(to_primary_cursor_threshold_view(item))
    return views


def sum_primary_cursor_threshold_view(view: PrimaryCursorThresholdView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_expires_at) + parsed_accuracy


@dataclass
class PrimaryCursorThresholdManager:
    """Moves primary cursor thresholds through their life cycle and keeps a journal of what it did."""

    store: PrimaryCursorThresholdStore
    validator: PrimaryCursorThresholdValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryCursorThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryCursorThresholdStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryCursorThresholdStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor threshold {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_primary_cursor_threshold_manager(
    store: PrimaryCursorThresholdStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryCursorThresholdManager:
    return PrimaryCursorThresholdManager(
        store=store,
        validator=default_primary_cursor_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_cursor_threshold_engine(flags),
    )


def primary_cursor_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_primary_cursor_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-cursor-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_cursor_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_mapping_metrics_for_threshold(items: list[FallbackMappingMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_primary_cursor_thresholds_from_metric(
    items: list[FallbackMappingMetric],
) -> list[PrimaryCursorThreshold]:
    out: list[PrimaryCursorThreshold] = []
    for item in items:
        derived = new_primary_cursor_threshold(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_primary_cursor_threshold(item: PrimaryCursorThreshold) -> str:
    return classify_fallback_mapping_metric(item.projected_value())
