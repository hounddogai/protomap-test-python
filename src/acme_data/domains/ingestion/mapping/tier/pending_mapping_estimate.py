"""Pending mapping estimates: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.targets.regional_sync_run_score import RegionalSyncRunScore
from acme_data.domains.ingestion.sync_run.targets.sync_run_target import classify_sync_run_target
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PendingMappingEstimateStatus(StrEnum):
    """Where a pending mapping estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingMappingEstimate:
    """The record of a pending mapping estimate and its current status."""

    code: str
    label: str
    score: float
    floor_value: float
    window_days: int
    created_at: int
    priority: int
    description: str
    status: PendingMappingEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMappingEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingMappingEstimateStatus) -> bool:
        match self.status:
            case PendingMappingEstimateStatus.NEW:
                match next_:
                    case PendingMappingEstimateStatus.DONE:
                        return True
                return False
            case PendingMappingEstimateStatus.QUEUED:
                return next_ == PendingMappingEstimateStatus.RUNNING
            case PendingMappingEstimateStatus.RUNNING:
                match next_:
                    case PendingMappingEstimateStatus.DONE:
                        return True
                return False
            case PendingMappingEstimateStatus.DONE:
                return next_ == PendingMappingEstimateStatus.FAILED
        return False

    def move_to(self, next_: PendingMappingEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending mapping estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(float(self.window_days) * self.score, 2)

    def copy(self) -> PendingMappingEstimate:
        return PendingMappingEstimate(
            code=self.code,
            label=self.label,
            score=self.score,
            floor_value=self.floor_value,
            window_days=self.window_days,
            created_at=self.created_at,
            priority=self.priority,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_mapping_estimate(code: str, label: str) -> PendingMappingEstimate:
    """Starts a pending mapping estimate in status new."""
    return PendingMappingEstimate(
        code=code,
        label=label,
        score=0.0,
        floor_value=0.0,
        window_days=0,
        created_at=0,
        priority=0,
        description="",
        status=PendingMappingEstimateStatus.NEW,
    )


class PendingMappingEstimateRule(Protocol):
    """A rule a pending mapping estimate must pass. Check returns its problems, or none."""

    def check(self, item: PendingMappingEstimate) -> list[str]: ...


@dataclass
class PendingMappingEstimateCodePrefixRule:
    prefix: str

    def check(self, item: PendingMappingEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingMappingEstimateRequiredDescriptionRule:
    message: str

    def check(self, item: PendingMappingEstimate) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingMappingEstimateCodeLengthRule:
    max_length: int

    def check(self, item: PendingMappingEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMappingEstimateAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: PendingMappingEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is stale"]
        return []


@dataclass
class PendingMappingEstimateRequiredLabelRule:
    message: str

    def check(self, item: PendingMappingEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingMappingEstimateScoreRangeRule:
    min: float
    max: float

    def check(self, item: PendingMappingEstimate) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingMappingEstimateValidator:
    """Runs every rule of a pending mapping estimate."""

    rules: list[PendingMappingEstimateRule]

    def validate(self, item: PendingMappingEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingMappingEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingMappingEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_mapping_estimate_validator() -> PendingMappingEstimateValidator:
    return PendingMappingEstimateValidator(
        rules=[PendingMappingEstimateCodePrefixRule(prefix="ACM"), PendingMappingEstimateRequiredDescriptionRule(message="pending mapping estimate needs this field"), PendingMappingEstimateCodeLengthRule(max_length=16), PendingMappingEstimateAllowedDescriptionRule(allowed=["default"]), PendingMappingEstimateRequiredLabelRule(message="pending mapping estimate needs a value"), PendingMappingEstimateScoreRangeRule(min=2.4, max=1845.3)],
    )


class PendingMappingEstimateStore(Protocol):
    """Keeps pending mapping estimates by code."""

    def find(self, code: str) -> PendingMappingEstimate | None: ...

    def save(self, item: PendingMappingEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingMappingEstimate]: ...


@dataclass
class MemoryPendingMappingEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingMappingEstimate]
    order: list[str]

    def find(self, code: str) -> PendingMappingEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingMappingEstimate) -> None:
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

    def list(self) -> list[PendingMappingEstimate]:
        out: list[PendingMappingEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_mapping_estimate_store() -> PendingMappingEstimateStore:
    return MemoryPendingMappingEstimateStore(items={}, order=[])


@dataclass
class CachedPendingMappingEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingMappingEstimateStore
    entries: dict[str, PendingMappingEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingMappingEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingMappingEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingMappingEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingMappingEstimate]:
        return self.inner.list()


def new_cached_pending_mapping_estimate_store(
    inner: MemoryPendingMappingEstimateStore,
    ttl: int,
    clock: Clock,
) -> PendingMappingEstimateStore:
    return CachedPendingMappingEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingMappingEstimateQuery:
    """Selects pending mapping estimates. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingMappingEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingMappingEstimate]) -> list[PendingMappingEstimate]:
        matched: list[PendingMappingEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_mapping_estimates(
    store: PendingMappingEstimateStore,
    query: PendingMappingEstimateQuery,
) -> list[PendingMappingEstimate]:
    return query.apply(store.list())


@dataclass
class PendingMappingEstimateView:
    """How screens and exports show a pending mapping estimate."""

    code: str
    label_text: str
    score: str
    floor_value_text: str
    window_days: str
    created_at: str
    priority_text: str
    description: str
    status_label: str


def to_pending_mapping_estimate_view(item: PendingMappingEstimate) -> PendingMappingEstimateView:
    return PendingMappingEstimateView(
        code=item.code,
        label_text=item.label,
        score=format(item.score, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        window_days=str(item.window_days),
        created_at=str(item.created_at),
        priority_text=str(item.priority),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_pending_mapping_estimate_views(items: list[PendingMappingEstimate]) -> list[PendingMappingEstimateView]:
    views: list[PendingMappingEstimateView] = []
    for item in items:
        views.append(to_pending_mapping_estimate_view(item))
    return views


def sum_pending_mapping_estimate_view(view: PendingMappingEstimateView) -> float:
    parsed_score = float(view.score)
    parsed_floor_value = float(view.floor_value_text)
    parsed_window_days = int(view.window_days)
    return parsed_score + parsed_floor_value + float(parsed_window_days)


@dataclass
class PendingMappingEstimateWorkflow:
    """Moves pending mapping estimates through their life cycle and keeps a journal of what it did."""

    store: PendingMappingEstimateStore
    validator: PendingMappingEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending mapping estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingMappingEstimateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending mapping estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingMappingEstimateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_mapping_estimate_workflow(
    store: PendingMappingEstimateStore,
    clock: Clock,
) -> PendingMappingEstimateWorkflow:
    return PendingMappingEstimateWorkflow(
        store=store,
        validator=default_pending_mapping_estimate_validator(),
        clock=clock,
        journal=[],
    )


def pending_mapping_estimate_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def pending_mapping_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_mapping_estimate(score: float) -> str:
    """Names the band a pending mapping estimate score falls in."""
    if score < 1.2:
        return "medium"
    if score < 5.7:
        return "ok"
    if score < 38.8:
        return "elevated"
    return "minimal"


def merge_pending_mapping_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_sync_run_scores_for_estimate(items: list[RegionalSyncRunScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_mapping_estimates_from_score(items: list[RegionalSyncRunScore]) -> list[PendingMappingEstimate]:
    out: list[PendingMappingEstimate] = []
    for item in items:
        derived = new_pending_mapping_estimate(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_pending_mapping_estimate(item: PendingMappingEstimate) -> str:
    return classify_sync_run_target(item.effective_load())
