"""Regional feature view assignments: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.run_review.batched_training_run_batch import BatchedTrainingRunBatch
from acme_data.domains.mlops.training_run.run_review.tiered_training_run_review import (
    classify_tiered_training_run_review,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalFeatureViewAssignmentStatus(StrEnum):
    """Where a regional feature view assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalFeatureViewAssignment:
    """One regional feature view assignment, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    expires_at: int
    summary: str
    visible: bool
    model_id: str
    status: RegionalFeatureViewAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalFeatureViewAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalFeatureViewAssignmentStatus) -> bool:
        match self.status:
            case RegionalFeatureViewAssignmentStatus.IDLE:
                match next_:
                    case RegionalFeatureViewAssignmentStatus.STOPPED:
                        return True
                return False
            case RegionalFeatureViewAssignmentStatus.WARMING:
                return next_ == RegionalFeatureViewAssignmentStatus.READY or next_ == RegionalFeatureViewAssignmentStatus.DRAINING
            case RegionalFeatureViewAssignmentStatus.READY:
                return next_ == RegionalFeatureViewAssignmentStatus.STOPPED
            case RegionalFeatureViewAssignmentStatus.DRAINING:
                return next_ == RegionalFeatureViewAssignmentStatus.STOPPED
        return False

    def move_to(self, next_: RegionalFeatureViewAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional feature view assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> RegionalFeatureViewAssignment:
        return RegionalFeatureViewAssignment(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            expires_at=self.expires_at,
            summary=self.summary,
            visible=self.visible,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_feature_view_assignment(code: str, title: str) -> RegionalFeatureViewAssignment:
    """Starts a regional feature view assignment in status idle."""
    return RegionalFeatureViewAssignment(
        code=code,
        title=title,
        dataset_id="",
        expires_at=0,
        summary="",
        visible=False,
        model_id="",
        status=RegionalFeatureViewAssignmentStatus.IDLE,
    )


class RegionalFeatureViewAssignmentRule(Protocol):
    """A rule a regional feature view assignment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalFeatureViewAssignment) -> list[str]: ...


@dataclass
class RegionalFeatureViewAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: RegionalFeatureViewAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalFeatureViewAssignmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalFeatureViewAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class RegionalFeatureViewAssignmentVisibleGuardRule:
    limit: int

    def check(self, item: RegionalFeatureViewAssignment) -> list[str]:
        if item.visible and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class RegionalFeatureViewAssignmentRequiredDatasetIdRule:
    message: str

    def check(self, item: RegionalFeatureViewAssignment) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalFeatureViewAssignmentValidator:
    """Runs every rule of a regional feature view assignment."""

    rules: list[RegionalFeatureViewAssignmentRule]

    def validate(self, item: RegionalFeatureViewAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalFeatureViewAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalFeatureViewAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_feature_view_assignment_validator() -> RegionalFeatureViewAssignmentValidator:
    return RegionalFeatureViewAssignmentValidator(
        rules=[RegionalFeatureViewAssignmentTitleLengthRule(max_length=80), RegionalFeatureViewAssignmentAllowedCodeRule(allowed=["seasonal", "fallback", "tiered"]), RegionalFeatureViewAssignmentVisibleGuardRule(limit=1000), RegionalFeatureViewAssignmentRequiredDatasetIdRule(message="regional feature view assignment needs a value")],
    )


class RegionalFeatureViewAssignmentStore(Protocol):
    """Keeps regional feature view assignments by code."""

    def find(self, code: str) -> RegionalFeatureViewAssignment | None: ...

    def save(self, item: RegionalFeatureViewAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalFeatureViewAssignment]: ...


@dataclass
class MemoryRegionalFeatureViewAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalFeatureViewAssignment]
    order: list[str]

    def find(self, code: str) -> RegionalFeatureViewAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalFeatureViewAssignment) -> None:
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

    def list(self) -> list[RegionalFeatureViewAssignment]:
        out: list[RegionalFeatureViewAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_feature_view_assignment_store() -> RegionalFeatureViewAssignmentStore:
    return MemoryRegionalFeatureViewAssignmentStore(items={}, order=[])


@dataclass
class CachedRegionalFeatureViewAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalFeatureViewAssignmentStore
    entries: dict[str, RegionalFeatureViewAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalFeatureViewAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalFeatureViewAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalFeatureViewAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalFeatureViewAssignment]:
        return self.inner.list()


def new_cached_regional_feature_view_assignment_store(
    inner: MemoryRegionalFeatureViewAssignmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalFeatureViewAssignmentStore:
    return CachedRegionalFeatureViewAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalFeatureViewAssignmentQuery:
    """Selects regional feature view assignments. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalFeatureViewAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalFeatureViewAssignment]) -> list[RegionalFeatureViewAssignment]:
        matched: list[RegionalFeatureViewAssignment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_feature_view_assignments(
    store: RegionalFeatureViewAssignmentStore,
    query: RegionalFeatureViewAssignmentQuery,
) -> list[RegionalFeatureViewAssignment]:
    return query.apply(store.list())


class RegionalFeatureViewAssignmentModifier(Protocol):
    """One step of the regional feature view assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalFeatureViewAssignment, value: float) -> float: ...


@dataclass
class FlaggedRegionalFeatureViewAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalFeatureViewAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalFeatureViewAssignmentExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: RegionalFeatureViewAssignment, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MinimumRegionalFeatureViewAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalFeatureViewAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalFeatureViewAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalFeatureViewAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalFeatureViewAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalFeatureViewAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleRegionalFeatureViewAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalFeatureViewAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalFeatureViewAssignmentEngine:
    """Runs the regional feature view assignment steps in order and keeps a trace of each."""

    steps: list[RegionalFeatureViewAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalFeatureViewAssignment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalFeatureViewAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_feature_view_assignment_engine(flags: Registry) -> RegionalFeatureViewAssignmentEngine:
    return RegionalFeatureViewAssignmentEngine(
        steps=[FlaggedRegionalFeatureViewAssignmentAdjuster(flags=flags, flag="regional-feature-view-assignment-capped", percent=-7.0), RegionalFeatureViewAssignmentExpiresAtOffsetAdjuster(weight=0.48), MinimumRegionalFeatureViewAssignmentAdjuster(minimum=37.7), PercentRegionalFeatureViewAssignmentAdjuster(percent=-1.8), RoundingRegionalFeatureViewAssignmentAdjuster(step=5.0), TitleRegionalFeatureViewAssignmentAdjuster(factors={"east": 1.33, "south": 1.08})],
        trace=[],
        floor=1.8,
        ceiling=75587.3,
    )


@dataclass
class RegionalFeatureViewAssignmentView:
    """How screens and exports show a regional feature view assignment."""

    code: str
    title_text: str
    dataset_id_text: str
    expires_at_text: str
    summary: str
    visible: str
    model_id: str
    status_label: str


def to_regional_feature_view_assignment_view(
    item: RegionalFeatureViewAssignment,
) -> RegionalFeatureViewAssignmentView:
    return RegionalFeatureViewAssignmentView(
        code=item.code,
        title_text=item.title,
        dataset_id_text=item.dataset_id,
        expires_at_text=str(item.expires_at),
        summary=item.summary,
        visible=f"{item.visible}",
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_feature_view_assignment_views(
    items: list[RegionalFeatureViewAssignment],
) -> list[RegionalFeatureViewAssignmentView]:
    views: list[RegionalFeatureViewAssignmentView] = []
    for item in items:
        views.append(to_regional_feature_view_assignment_view(item))
    return views


def sum_regional_feature_view_assignment_view(view: RegionalFeatureViewAssignmentView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_expires_at)


@dataclass
class RegionalFeatureViewAssignmentManager:
    """Moves regional feature view assignments through their life cycle and keeps a journal of what it did."""

    store: RegionalFeatureViewAssignmentStore
    validator: RegionalFeatureViewAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: RegionalFeatureViewAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional feature view assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalFeatureViewAssignmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional feature view assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalFeatureViewAssignmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional feature view assignment {code} not found")
        result = self.engine.price(item)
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


def new_regional_feature_view_assignment_manager(
    store: RegionalFeatureViewAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> RegionalFeatureViewAssignmentManager:
    return RegionalFeatureViewAssignmentManager(
        store=store,
        validator=default_regional_feature_view_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_feature_view_assignment_engine(flags),
    )


def regional_feature_view_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98800.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98800.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_feature_view_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_feature_view_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_regional_feature_view_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-feature-view-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_training_run_batches_for_assignment(items: list[BatchedTrainingRunBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_regional_feature_view_assignments_from_batch(
    items: list[BatchedTrainingRunBatch],
) -> list[RegionalFeatureViewAssignment]:
    out: list[RegionalFeatureViewAssignment] = []
    for item in items:
        derived = new_regional_feature_view_assignment(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_regional_feature_view_assignment(item: RegionalFeatureViewAssignment) -> str:
    return classify_tiered_training_run_review(item.measured_value())
