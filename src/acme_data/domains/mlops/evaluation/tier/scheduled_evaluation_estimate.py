"""Scheduled evaluation estimates: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.batch.training_run_window import (
    TrainingRunWindow,
    training_run_window_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ScheduledEvaluationEstimateStatus(StrEnum):
    """Where a scheduled evaluation estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledEvaluationEstimate:
    """A scheduled evaluation estimate. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    external_ref: str
    cost: float
    accuracy: float
    watermark: int
    status: ScheduledEvaluationEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationEstimateStatus) -> bool:
        match self.status:
            case ScheduledEvaluationEstimateStatus.IDLE:
                match next_:
                    case ScheduledEvaluationEstimateStatus.READY | ScheduledEvaluationEstimateStatus.DRAINING:
                        return True
                return False
            case ScheduledEvaluationEstimateStatus.WARMING:
                match next_:
                    case ScheduledEvaluationEstimateStatus.DRAINING | ScheduledEvaluationEstimateStatus.STOPPED:
                        return True
                return False
            case ScheduledEvaluationEstimateStatus.READY:
                match next_:
                    case ScheduledEvaluationEstimateStatus.STOPPED:
                        return True
                return False
            case ScheduledEvaluationEstimateStatus.DRAINING:
                match next_:
                    case ScheduledEvaluationEstimateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledEvaluationEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled evaluation estimate'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.cost - self.accuracy, 2)

    def copy(self) -> ScheduledEvaluationEstimate:
        return ScheduledEvaluationEstimate(
            code=self.code,
            title=self.title,
            weight=self.weight,
            external_ref=self.external_ref,
            cost=self.cost,
            accuracy=self.accuracy,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_evaluation_estimate(code: str, title: str) -> ScheduledEvaluationEstimate:
    """Starts a scheduled evaluation estimate in status idle."""
    return ScheduledEvaluationEstimate(
        code=code,
        title=title,
        weight=0.0,
        external_ref="",
        cost=0.0,
        accuracy=0.0,
        watermark=0,
        status=ScheduledEvaluationEstimateStatus.IDLE,
    )


class ScheduledEvaluationEstimateRule(Protocol):
    """A rule a scheduled evaluation estimate must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledEvaluationEstimate) -> list[str]: ...


@dataclass
class ScheduledEvaluationEstimateWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledEvaluationEstimate) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledEvaluationEstimateCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledEvaluationEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledEvaluationEstimateRequiredTitleRule:
    message: str

    def check(self, item: ScheduledEvaluationEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledEvaluationEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class ScheduledEvaluationEstimateValidator:
    """Runs every rule of a scheduled evaluation estimate."""

    rules: list[ScheduledEvaluationEstimateRule]

    def validate(self, item: ScheduledEvaluationEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledEvaluationEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledEvaluationEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_evaluation_estimate_validator() -> ScheduledEvaluationEstimateValidator:
    return ScheduledEvaluationEstimateValidator(
        rules=[ScheduledEvaluationEstimateWeightRangeRule(min=9.0, max=340.3), ScheduledEvaluationEstimateCodePrefixRule(prefix="Q"), ScheduledEvaluationEstimateRequiredTitleRule(message="scheduled evaluation estimate needs this field"), ScheduledEvaluationEstimateAllowedCodeRule(allowed=["tiered"])],
    )


class ScheduledEvaluationEstimateStore(Protocol):
    """Keeps scheduled evaluation estimates by code."""

    def find(self, code: str) -> ScheduledEvaluationEstimate | None: ...

    def save(self, item: ScheduledEvaluationEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledEvaluationEstimate]: ...


@dataclass
class MemoryScheduledEvaluationEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledEvaluationEstimate]
    order: list[str]

    def find(self, code: str) -> ScheduledEvaluationEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledEvaluationEstimate) -> None:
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

    def list(self) -> list[ScheduledEvaluationEstimate]:
        out: list[ScheduledEvaluationEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_evaluation_estimate_store() -> ScheduledEvaluationEstimateStore:
    return MemoryScheduledEvaluationEstimateStore(items={}, order=[])


@dataclass
class CachedScheduledEvaluationEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledEvaluationEstimateStore
    entries: dict[str, ScheduledEvaluationEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledEvaluationEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledEvaluationEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledEvaluationEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledEvaluationEstimate]:
        return self.inner.list()


def new_cached_scheduled_evaluation_estimate_store(
    inner: MemoryScheduledEvaluationEstimateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledEvaluationEstimateStore:
    return CachedScheduledEvaluationEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledEvaluationEstimateQuery:
    """Selects scheduled evaluation estimates. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledEvaluationEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledEvaluationEstimate]) -> list[ScheduledEvaluationEstimate]:
        matched: list[ScheduledEvaluationEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_evaluation_estimates(
    store: ScheduledEvaluationEstimateStore,
    query: ScheduledEvaluationEstimateQuery,
) -> list[ScheduledEvaluationEstimate]:
    return query.apply(store.list())


@dataclass
class ScheduledEvaluationEstimateView:
    """How screens and exports show a scheduled evaluation estimate."""

    code_text: str
    title_text: str
    weight: str
    external_ref: str
    cost: str
    accuracy: str
    watermark: str
    status_label: str


def to_scheduled_evaluation_estimate_view(item: ScheduledEvaluationEstimate) -> ScheduledEvaluationEstimateView:
    return ScheduledEvaluationEstimateView(
        code_text=truncate(item.code, 64),
        title_text=truncate(item.title, 64),
        weight=format(item.weight, ".2f"),
        external_ref=truncate(item.external_ref, 120),
        cost=format(item.cost, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_evaluation_estimate_views(
    items: list[ScheduledEvaluationEstimate],
) -> list[ScheduledEvaluationEstimateView]:
    views: list[ScheduledEvaluationEstimateView] = []
    for item in items:
        views.append(to_scheduled_evaluation_estimate_view(item))
    return views


def sum_scheduled_evaluation_estimate_view(view: ScheduledEvaluationEstimateView) -> float:
    parsed_weight = float(view.weight)
    parsed_cost = float(view.cost)
    parsed_accuracy = float(view.accuracy)
    return parsed_weight + parsed_cost + parsed_accuracy


@dataclass
class ScheduledEvaluationEstimateManager:
    """Moves scheduled evaluation estimates through their life cycle and keeps a journal of what it did."""

    store: ScheduledEvaluationEstimateStore
    validator: ScheduledEvaluationEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledEvaluationEstimateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledEvaluationEstimateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_scheduled_evaluation_estimate_manager(
    store: ScheduledEvaluationEstimateStore,
    clock: Clock,
) -> ScheduledEvaluationEstimateManager:
    return ScheduledEvaluationEstimateManager(
        store=store,
        validator=default_scheduled_evaluation_estimate_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_evaluation_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_scheduled_evaluation_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_evaluation_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_training_run_windows_for_estimate(items: list[TrainingRunWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_scheduled_evaluation_estimates_from_window(
    items: list[TrainingRunWindow],
) -> list[ScheduledEvaluationEstimate]:
    out: list[ScheduledEvaluationEstimate] = []
    for item in items:
        derived = new_scheduled_evaluation_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_scheduled_evaluation_estimate(item: ScheduledEvaluationEstimate) -> str:
    return training_run_window_bucket(item.projected_exposure())
