"""Adaptive feature view schedules: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.threshold.capped_training_run_threshold import (
    capped_training_run_threshold_weight,
)
from acme_data.domains.mlops.training_run.threshold.pending_training_run_summary import PendingTrainingRunSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class AdaptiveFeatureViewScheduleStatus(StrEnum):
    """Where a adaptive feature view schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveFeatureViewSchedule:
    """The record of a adaptive feature view schedule and its current status."""

    code: str
    label: str
    budget: float
    checksum: str
    attempts: int
    currency: str
    status: AdaptiveFeatureViewScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveFeatureViewScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveFeatureViewScheduleStatus) -> bool:
        match self.status:
            case AdaptiveFeatureViewScheduleStatus.OPEN:
                match next_:
                    case AdaptiveFeatureViewScheduleStatus.IN_REVIEW | AdaptiveFeatureViewScheduleStatus.REOPENED:
                        return True
                return False
            case AdaptiveFeatureViewScheduleStatus.IN_REVIEW:
                match next_:
                    case AdaptiveFeatureViewScheduleStatus.RESOLVED | AdaptiveFeatureViewScheduleStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveFeatureViewScheduleStatus.RESOLVED:
                return next_ == AdaptiveFeatureViewScheduleStatus.REOPENED or next_ == AdaptiveFeatureViewScheduleStatus.ARCHIVED
            case AdaptiveFeatureViewScheduleStatus.REOPENED:
                return next_ == AdaptiveFeatureViewScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveFeatureViewScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive feature view schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(self.budget - float(self.attempts), 2)

    def copy(self) -> AdaptiveFeatureViewSchedule:
        return AdaptiveFeatureViewSchedule(
            code=self.code,
            label=self.label,
            budget=self.budget,
            checksum=self.checksum,
            attempts=self.attempts,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_feature_view_schedule(code: str, label: str) -> AdaptiveFeatureViewSchedule:
    """Starts a adaptive feature view schedule in status open."""
    return AdaptiveFeatureViewSchedule(
        code=code,
        label=label,
        budget=0.0,
        checksum="",
        attempts=0,
        currency="",
        status=AdaptiveFeatureViewScheduleStatus.OPEN,
    )


class AdaptiveFeatureViewScheduleRule(Protocol):
    """A rule a adaptive feature view schedule must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveFeatureViewSchedule) -> list[str]: ...


@dataclass
class AdaptiveFeatureViewScheduleCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveFeatureViewSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveFeatureViewScheduleAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: AdaptiveFeatureViewSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is stale"]
        return []


@dataclass
class AdaptiveFeatureViewScheduleCurrencyLengthRule:
    max_length: int

    def check(self, item: AdaptiveFeatureViewSchedule) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveFeatureViewScheduleRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveFeatureViewSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveFeatureViewScheduleValidator:
    """Runs every rule of a adaptive feature view schedule."""

    rules: list[AdaptiveFeatureViewScheduleRule]

    def validate(self, item: AdaptiveFeatureViewSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveFeatureViewSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveFeatureViewSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_feature_view_schedule_validator() -> AdaptiveFeatureViewScheduleValidator:
    return AdaptiveFeatureViewScheduleValidator(
        rules=[AdaptiveFeatureViewScheduleCodePrefixRule(prefix="OPS"), AdaptiveFeatureViewScheduleAllowedCurrencyRule(allowed=["regional", "seasonal", "global"]), AdaptiveFeatureViewScheduleCurrencyLengthRule(max_length=86400), AdaptiveFeatureViewScheduleRequiredCodeRule(message="adaptive feature view schedule needs this field")],
    )


class AdaptiveFeatureViewScheduleStore(Protocol):
    """Keeps adaptive feature view schedules by code."""

    def find(self, code: str) -> AdaptiveFeatureViewSchedule | None: ...

    def save(self, item: AdaptiveFeatureViewSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveFeatureViewSchedule]: ...


@dataclass
class MemoryAdaptiveFeatureViewScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveFeatureViewSchedule]
    order: list[str]

    def find(self, code: str) -> AdaptiveFeatureViewSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveFeatureViewSchedule) -> None:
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

    def list(self) -> list[AdaptiveFeatureViewSchedule]:
        out: list[AdaptiveFeatureViewSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_feature_view_schedule_store() -> AdaptiveFeatureViewScheduleStore:
    return MemoryAdaptiveFeatureViewScheduleStore(items={}, order=[])


@dataclass
class CachedAdaptiveFeatureViewScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveFeatureViewScheduleStore
    entries: dict[str, AdaptiveFeatureViewSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveFeatureViewSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveFeatureViewSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveFeatureViewSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveFeatureViewSchedule]:
        return self.inner.list()


def new_cached_adaptive_feature_view_schedule_store(
    inner: MemoryAdaptiveFeatureViewScheduleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveFeatureViewScheduleStore:
    return CachedAdaptiveFeatureViewScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveFeatureViewScheduleQuery:
    """Selects adaptive feature view schedules. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveFeatureViewSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveFeatureViewSchedule]) -> list[AdaptiveFeatureViewSchedule]:
        matched: list[AdaptiveFeatureViewSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_feature_view_schedules(
    store: AdaptiveFeatureViewScheduleStore,
    query: AdaptiveFeatureViewScheduleQuery,
) -> list[AdaptiveFeatureViewSchedule]:
    return query.apply(store.list())


class AdaptiveFeatureViewScheduleAdjuster(Protocol):
    """One step of the adaptive feature view schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveFeatureViewSchedule, value: float) -> float: ...


@dataclass
class CapAdaptiveFeatureViewScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveFeatureViewSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveFeatureViewScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveFeatureViewSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveFeatureViewScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveFeatureViewSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveFeatureViewScheduleEngine:
    """Runs the adaptive feature view schedule steps in order and keeps a trace of each."""

    steps: list[AdaptiveFeatureViewScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveFeatureViewSchedule) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[AdaptiveFeatureViewSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_feature_view_schedule_engine(flags: Registry) -> AdaptiveFeatureViewScheduleEngine:
    return AdaptiveFeatureViewScheduleEngine(
        steps=[CapAdaptiveFeatureViewScheduleAdjuster(cap=24330.0), FlaggedAdaptiveFeatureViewScheduleAdjuster(flags=flags, flag="adaptive-feature-view-schedule-rolling", percent=1.6), PercentAdaptiveFeatureViewScheduleAdjuster(percent=3.5)],
        trace=[],
        floor=3.5,
        ceiling=15631.8,
    )


@dataclass
class AdaptiveFeatureViewScheduleView:
    """How screens and exports show a adaptive feature view schedule."""

    code_text: str
    label: str
    budget: str
    checksum_text: str
    attempts: str
    currency: str
    status_label: str


def to_adaptive_feature_view_schedule_view(item: AdaptiveFeatureViewSchedule) -> AdaptiveFeatureViewScheduleView:
    return AdaptiveFeatureViewScheduleView(
        code_text=truncate(item.code, 120),
        label=item.label,
        budget=format(item.budget, ".2f"),
        checksum_text=item.checksum,
        attempts=str(item.attempts),
        currency=truncate(item.currency, 80),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_feature_view_schedule_views(
    items: list[AdaptiveFeatureViewSchedule],
) -> list[AdaptiveFeatureViewScheduleView]:
    views: list[AdaptiveFeatureViewScheduleView] = []
    for item in items:
        views.append(to_adaptive_feature_view_schedule_view(item))
    return views


def sum_adaptive_feature_view_schedule_view(view: AdaptiveFeatureViewScheduleView) -> float:
    parsed_budget = float(view.budget)
    parsed_attempts = int(view.attempts)
    return parsed_budget + float(parsed_attempts)


@dataclass
class AdaptiveFeatureViewScheduleManager:
    """Moves adaptive feature view schedules through their life cycle and keeps a journal of what it did."""

    store: AdaptiveFeatureViewScheduleStore
    validator: AdaptiveFeatureViewScheduleValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveFeatureViewScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive feature view schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveFeatureViewScheduleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive feature view schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveFeatureViewScheduleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive feature view schedule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_adaptive_feature_view_schedule_manager(
    store: AdaptiveFeatureViewScheduleStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveFeatureViewScheduleManager:
    return AdaptiveFeatureViewScheduleManager(
        store=store,
        validator=default_adaptive_feature_view_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_feature_view_schedule_engine(flags),
    )


def adaptive_feature_view_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55241.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55241.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_adaptive_feature_view_schedule(score: float) -> str:
    """Names the band a adaptive feature view schedule score falls in."""
    if score < 24.3:
        return "ok"
    if score < 33.3:
        return "elevated"
    if score < 74.8:
        return "high"
    return "watch"


def summarize_pending_training_run_summaries_for_schedule(
    items: list[PendingTrainingRunSummary],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_feature_view_schedules_from_summary(
    items: list[PendingTrainingRunSummary],
) -> list[AdaptiveFeatureViewSchedule]:
    out: list[AdaptiveFeatureViewSchedule] = []
    for item in items:
        derived = new_adaptive_feature_view_schedule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_adaptive_feature_view_schedule(item: AdaptiveFeatureViewSchedule) -> float:
    return capped_training_run_threshold_weight(3, True)
