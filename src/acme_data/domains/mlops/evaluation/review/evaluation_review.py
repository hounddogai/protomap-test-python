"""Evaluation reviews: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.shadow_override.scheduled_shadow_override import (
    ScheduledShadowOverride,
    classify_scheduled_shadow_override,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class EvaluationReviewStatus(StrEnum):
    """Where a evaluation review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class EvaluationReview:
    """The record of a evaluation review and its current status."""

    code: str
    label: str
    model_id: str
    limit: int
    budget: float
    owner_id: str
    maximum: float
    row_count: int
    bytes_scanned: int
    status: EvaluationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: EvaluationReviewStatus) -> bool:
        match self.status:
            case EvaluationReviewStatus.DRAFT:
                match next_:
                    case EvaluationReviewStatus.CLOSED:
                        return True
                return False
            case EvaluationReviewStatus.PENDING:
                match next_:
                    case EvaluationReviewStatus.ACTIVE:
                        return True
                return False
            case EvaluationReviewStatus.ACTIVE:
                return next_ == EvaluationReviewStatus.CLOSED
            case EvaluationReviewStatus.SUSPENDED:
                match next_:
                    case EvaluationReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_total(self) -> float:
        return round(self.budget + float(self.bytes_scanned), 2)

    def copy(self) -> EvaluationReview:
        return EvaluationReview(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            limit=self.limit,
            budget=self.budget,
            owner_id=self.owner_id,
            maximum=self.maximum,
            row_count=self.row_count,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_evaluation_review(code: str, label: str) -> EvaluationReview:
    """Starts a evaluation review in status draft."""
    return EvaluationReview(
        code=code,
        label=label,
        model_id="",
        limit=0,
        budget=0.0,
        owner_id="",
        maximum=0.0,
        row_count=0,
        bytes_scanned=0,
        status=EvaluationReviewStatus.DRAFT,
    )


class EvaluationReviewRule(Protocol):
    """A rule a evaluation review must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationReview) -> list[str]: ...


@dataclass
class EvaluationReviewModelIdLengthRule:
    max_length: int

    def check(self, item: EvaluationReview) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationReviewLabelLengthRule:
    max_length: int

    def check(self, item: EvaluationReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationReviewAllowedLabelRule:
    allowed: list[str]

    def check(self, item: EvaluationReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class EvaluationReviewMaximumRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationReview) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class EvaluationReviewValidator:
    """Runs every rule of a evaluation review."""

    rules: list[EvaluationReviewRule]

    def validate(self, item: EvaluationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_review_validator() -> EvaluationReviewValidator:
    return EvaluationReviewValidator(
        rules=[EvaluationReviewModelIdLengthRule(max_length=32), EvaluationReviewLabelLengthRule(max_length=120), EvaluationReviewAllowedLabelRule(allowed=["lenient", "weighted"]), EvaluationReviewMaximumRangeRule(min=0.2, max=3690.2)],
    )


class EvaluationReviewStore(Protocol):
    """Keeps evaluation reviews by code."""

    def find(self, code: str) -> EvaluationReview | None: ...

    def save(self, item: EvaluationReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationReview]: ...


@dataclass
class MemoryEvaluationReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationReview]
    order: list[str]

    def find(self, code: str) -> EvaluationReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationReview) -> None:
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

    def list(self) -> list[EvaluationReview]:
        out: list[EvaluationReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_review_store() -> EvaluationReviewStore:
    return MemoryEvaluationReviewStore(items={}, order=[])


@dataclass
class CachedEvaluationReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationReviewStore
    entries: dict[str, EvaluationReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationReview]:
        return self.inner.list()


def new_cached_evaluation_review_store(
    inner: MemoryEvaluationReviewStore,
    ttl: int,
    clock: Clock,
) -> EvaluationReviewStore:
    return CachedEvaluationReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationReviewQuery:
    """Selects evaluation reviews. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationReview]) -> list[EvaluationReview]:
        matched: list[EvaluationReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_reviews(store: EvaluationReviewStore, query: EvaluationReviewQuery) -> list[EvaluationReview]:
    return query.apply(store.list())


class EvaluationReviewStep(Protocol):
    """One step of the evaluation review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationReview, value: float) -> float: ...


@dataclass
class EvaluationReviewRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: EvaluationReview, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class MinimumEvaluationReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredEvaluationReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedEvaluationReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationReviewEngine:
    """Runs the evaluation review steps in order and keeps a trace of each."""

    steps: list[EvaluationReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: EvaluationReview) -> float:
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

    def evaluate_all(self, items: list[EvaluationReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_evaluation_review_engine(flags: Registry) -> EvaluationReviewEngine:
    return EvaluationReviewEngine(
        steps=[EvaluationReviewRowCountOffsetAdjuster(weight=0.88), MinimumEvaluationReviewAdjuster(minimum=31.5), TieredEvaluationReviewAdjuster(bounds=[840.0, 2094.0], rates=[0.95, 0.99]), FlaggedEvaluationReviewAdjuster(flags=flags, flag="evaluation-review-seasonal", percent=-9.1)],
        trace=[],
        floor=2.5,
        ceiling=76106.3,
    )


@dataclass
class EvaluationReviewView:
    """How screens and exports show a evaluation review."""

    code_text: str
    label_text: str
    model_id: str
    limit: str
    budget: str
    owner_id: str
    maximum: str
    row_count: str
    bytes_scanned: str
    status_label: str


def to_evaluation_review_view(item: EvaluationReview) -> EvaluationReviewView:
    return EvaluationReviewView(
        code_text=truncate(item.code, 40),
        label_text=item.label,
        model_id=item.model_id,
        limit=str(item.limit),
        budget=format(item.budget, ".2f"),
        owner_id=item.owner_id,
        maximum=format(item.maximum, ".2f"),
        row_count=str(item.row_count),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_review_views(items: list[EvaluationReview]) -> list[EvaluationReviewView]:
    views: list[EvaluationReviewView] = []
    for item in items:
        views.append(to_evaluation_review_view(item))
    return views


def sum_evaluation_review_view(view: EvaluationReviewView) -> float:
    parsed_limit = int(view.limit)
    parsed_budget = float(view.budget)
    parsed_maximum = float(view.maximum)
    return float(parsed_limit) + parsed_budget + parsed_maximum


@dataclass
class EvaluationReviewWorkflow:
    """Moves evaluation reviews through their life cycle and keeps a journal of what it did."""

    store: EvaluationReviewStore
    validator: EvaluationReviewValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation review {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation review {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_evaluation_review_workflow(
    store: EvaluationReviewStore,
    clock: Clock,
    flags: Registry,
) -> EvaluationReviewWorkflow:
    return EvaluationReviewWorkflow(
        store=store,
        validator=default_evaluation_review_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_review_engine(flags),
    )


def evaluation_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def evaluation_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_scheduled_shadow_overrides_for_review(items: list[ScheduledShadowOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_evaluation_reviews_from_override(items: list[ScheduledShadowOverride]) -> list[EvaluationReview]:
    out: list[EvaluationReview] = []
    for item in items:
        derived = new_evaluation_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_evaluation_review(item: EvaluationReview) -> str:
    return classify_scheduled_shadow_override(item.weighted_total())
