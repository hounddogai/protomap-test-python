"""Evaluation scores: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.budget.primary_deployment_budget import (
    PrimaryDeploymentBudget,
    primary_deployment_budget_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class EvaluationScoreStatus(StrEnum):
    """Where a evaluation score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationScore:
    """A evaluation score. Its code is unique within a tenant."""

    code: str
    label: str
    timezone: str
    summary: str
    accuracy: float
    checksum: str
    approved: bool
    source: str
    segment: str
    status: EvaluationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationScoreStatus) -> bool:
        match self.status:
            case EvaluationScoreStatus.NEW:
                match next_:
                    case EvaluationScoreStatus.QUEUED | EvaluationScoreStatus.RUNNING:
                        return True
                return False
            case EvaluationScoreStatus.QUEUED:
                match next_:
                    case EvaluationScoreStatus.DONE | EvaluationScoreStatus.FAILED:
                        return True
                return False
            case EvaluationScoreStatus.RUNNING:
                match next_:
                    case EvaluationScoreStatus.FAILED:
                        return True
                return False
            case EvaluationScoreStatus.DONE:
                return next_ == EvaluationScoreStatus.FAILED
        return False

    def move_to(self, next_: EvaluationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> EvaluationScore:
        return EvaluationScore(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            summary=self.summary,
            accuracy=self.accuracy,
            checksum=self.checksum,
            approved=self.approved,
            source=self.source,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_evaluation_score(code: str, label: str) -> EvaluationScore:
    """Starts a evaluation score in status new."""
    return EvaluationScore(
        code=code,
        label=label,
        timezone="",
        summary="",
        accuracy=0.0,
        checksum="",
        approved=False,
        source="",
        segment="",
        status=EvaluationScoreStatus.NEW,
    )


class EvaluationScoreRule(Protocol):
    """A rule a evaluation score must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationScore) -> list[str]: ...


@dataclass
class EvaluationScoreTimezoneLengthRule:
    max_length: int

    def check(self, item: EvaluationScore) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationScoreRequiredTimezoneRule:
    message: str

    def check(self, item: EvaluationScore) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationScoreSummaryLengthRule:
    max_length: int

    def check(self, item: EvaluationScore) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationScoreApprovedGuardRule:
    limit: float

    def check(self, item: EvaluationScore) -> list[str]:
        if item.approved and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while approved"]
        return []


@dataclass
class EvaluationScoreValidator:
    """Runs every rule of a evaluation score."""

    rules: list[EvaluationScoreRule]

    def validate(self, item: EvaluationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_score_validator() -> EvaluationScoreValidator:
    return EvaluationScoreValidator(
        rules=[EvaluationScoreTimezoneLengthRule(max_length=32), EvaluationScoreRequiredTimezoneRule(message="evaluation score needs a value"), EvaluationScoreSummaryLengthRule(max_length=64), EvaluationScoreApprovedGuardRule(limit=2.4)],
    )


class EvaluationScoreStore(Protocol):
    """Keeps evaluation scores by code."""

    def find(self, code: str) -> EvaluationScore | None: ...

    def save(self, item: EvaluationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationScore]: ...


@dataclass
class MemoryEvaluationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationScore]
    order: list[str]

    def find(self, code: str) -> EvaluationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationScore) -> None:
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

    def list(self) -> list[EvaluationScore]:
        out: list[EvaluationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_score_store() -> EvaluationScoreStore:
    return MemoryEvaluationScoreStore(items={}, order=[])


@dataclass
class CachedEvaluationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationScoreStore
    entries: dict[str, EvaluationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationScore]:
        return self.inner.list()


def new_cached_evaluation_score_store(
    inner: MemoryEvaluationScoreStore,
    ttl: int,
    clock: Clock,
) -> EvaluationScoreStore:
    return CachedEvaluationScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationScoreQuery:
    """Selects evaluation scores. Empty fields match all."""

    source: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationScore) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationScore]) -> list[EvaluationScore]:
        matched: list[EvaluationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_scores(store: EvaluationScoreStore, query: EvaluationScoreQuery) -> list[EvaluationScore]:
    return query.apply(store.list())


class EvaluationScoreModifier(Protocol):
    """One step of the evaluation score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationScore, value: float) -> float: ...


@dataclass
class EvaluationScoreAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: EvaluationScore, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class SourceEvaluationScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: EvaluationScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedEvaluationScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredEvaluationScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingEvaluationScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class EvaluationScoreEngine:
    """Runs the evaluation score steps in order and keeps a trace of each."""

    steps: list[EvaluationScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: EvaluationScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_evaluation_score_engine(flags: Registry) -> EvaluationScoreEngine:
    return EvaluationScoreEngine(
        steps=[EvaluationScoreAccuracyOffsetAdjuster(weight=0.35), SourceEvaluationScoreAdjuster(factors={"online": 1.16}), FlaggedEvaluationScoreAdjuster(flags=flags, flag="evaluation-score-regional", percent=-8.0), TieredEvaluationScoreAdjuster(bounds=[1480.0, 4029.0], rates=[1.16, 1.17]), RoundingEvaluationScoreAdjuster(step=5.0)],
        trace=[],
        floor=4.9,
        ceiling=19878.9,
    )


@dataclass
class EvaluationScoreView:
    """How screens and exports show a evaluation score."""

    code_text: str
    label_text: str
    timezone: str
    summary: str
    accuracy_text: str
    checksum_text: str
    approved: str
    source: str
    segment: str
    status_label: str


def to_evaluation_score_view(item: EvaluationScore) -> EvaluationScoreView:
    return EvaluationScoreView(
        code_text=item.code,
        label_text=truncate(item.label, 64),
        timezone=item.timezone,
        summary=item.summary,
        accuracy_text=format(item.accuracy, ".2f"),
        checksum_text=item.checksum,
        approved=f"{item.approved}",
        source=item.source,
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_score_views(items: list[EvaluationScore]) -> list[EvaluationScoreView]:
    views: list[EvaluationScoreView] = []
    for item in items:
        views.append(to_evaluation_score_view(item))
    return views


def sum_evaluation_score_view(view: EvaluationScoreView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    return parsed_accuracy


@dataclass
class EvaluationScoreDesk:
    """Moves evaluation scores through their life cycle and keeps a journal of what it did."""

    store: EvaluationScoreStore
    validator: EvaluationScoreValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation score {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationScoreStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationScoreStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation score {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_evaluation_score_desk(store: EvaluationScoreStore, clock: Clock, flags: Registry) -> EvaluationScoreDesk:
    return EvaluationScoreDesk(
        store=store,
        validator=default_evaluation_score_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_score_engine(flags),
    )


def evaluation_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5981.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5981.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_evaluation_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_deployment_budgets_for_score(items: list[PrimaryDeploymentBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_evaluation_scores_from_budget(items: list[PrimaryDeploymentBudget]) -> list[EvaluationScore]:
    out: list[EvaluationScore] = []
    for item in items:
        derived = new_evaluation_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_evaluation_score(item: EvaluationScore) -> str:
    return primary_deployment_budget_bucket(item.measured_value())
