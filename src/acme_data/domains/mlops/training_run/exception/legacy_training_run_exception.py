"""Legacy training run exceptions: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.adjustment.evaluation_adjustment import (
    EvaluationAdjustment,
    normalize_evaluation_adjustment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyTrainingRunExceptionStatus(StrEnum):
    """Where a legacy training run exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyTrainingRunException:
    """One legacy training run exception, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    summary: str
    duration_minutes: int
    retries: int
    rate: float
    status: LegacyTrainingRunExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTrainingRunExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyTrainingRunExceptionStatus) -> bool:
        match self.status:
            case LegacyTrainingRunExceptionStatus.NEW:
                match next_:
                    case LegacyTrainingRunExceptionStatus.QUEUED:
                        return True
                return False
            case LegacyTrainingRunExceptionStatus.QUEUED:
                return next_ == LegacyTrainingRunExceptionStatus.RUNNING or next_ == LegacyTrainingRunExceptionStatus.DONE
            case LegacyTrainingRunExceptionStatus.RUNNING:
                match next_:
                    case LegacyTrainingRunExceptionStatus.DONE | LegacyTrainingRunExceptionStatus.FAILED:
                        return True
                return False
            case LegacyTrainingRunExceptionStatus.DONE:
                match next_:
                    case LegacyTrainingRunExceptionStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTrainingRunExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy training run exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_load(self) -> float:
        return round(float(self.retries) + self.rate, 2)

    def copy(self) -> LegacyTrainingRunException:
        return LegacyTrainingRunException(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            summary=self.summary,
            duration_minutes=self.duration_minutes,
            retries=self.retries,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_training_run_exception(code: str, label: str) -> LegacyTrainingRunException:
    """Starts a legacy training run exception in status new."""
    return LegacyTrainingRunException(
        code=code,
        label=label,
        reviewer="",
        summary="",
        duration_minutes=0,
        retries=0,
        rate=0.0,
        status=LegacyTrainingRunExceptionStatus.NEW,
    )


class LegacyTrainingRunExceptionRule(Protocol):
    """A rule a legacy training run exception must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTrainingRunException) -> list[str]: ...


@dataclass
class LegacyTrainingRunExceptionCodeLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunExceptionCodePrefixRule:
    prefix: str

    def check(self, item: LegacyTrainingRunException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyTrainingRunExceptionSummaryLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunException) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunExceptionValidator:
    """Runs every rule of a legacy training run exception."""

    rules: list[LegacyTrainingRunExceptionRule]

    def validate(self, item: LegacyTrainingRunException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTrainingRunException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTrainingRunException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_training_run_exception_validator() -> LegacyTrainingRunExceptionValidator:
    return LegacyTrainingRunExceptionValidator(
        rules=[LegacyTrainingRunExceptionCodeLengthRule(max_length=255), LegacyTrainingRunExceptionCodePrefixRule(prefix="ACM"), LegacyTrainingRunExceptionSummaryLengthRule(max_length=64)],
    )


class LegacyTrainingRunExceptionStore(Protocol):
    """Keeps legacy training run exceptions by code."""

    def find(self, code: str) -> LegacyTrainingRunException | None: ...

    def save(self, item: LegacyTrainingRunException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTrainingRunException]: ...


@dataclass
class MemoryLegacyTrainingRunExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTrainingRunException]
    order: list[str]

    def find(self, code: str) -> LegacyTrainingRunException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTrainingRunException) -> None:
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

    def list(self) -> list[LegacyTrainingRunException]:
        out: list[LegacyTrainingRunException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_training_run_exception_store() -> LegacyTrainingRunExceptionStore:
    return MemoryLegacyTrainingRunExceptionStore(items={}, order=[])


@dataclass
class CachedLegacyTrainingRunExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTrainingRunExceptionStore
    entries: dict[str, LegacyTrainingRunException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTrainingRunException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTrainingRunException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTrainingRunException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTrainingRunException]:
        return self.inner.list()


def new_cached_legacy_training_run_exception_store(
    inner: MemoryLegacyTrainingRunExceptionStore,
    ttl: int,
    clock: Clock,
) -> LegacyTrainingRunExceptionStore:
    return CachedLegacyTrainingRunExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTrainingRunExceptionQuery:
    """Selects legacy training run exceptions. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTrainingRunException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTrainingRunException]) -> list[LegacyTrainingRunException]:
        matched: list[LegacyTrainingRunException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_training_run_exceptions(
    store: LegacyTrainingRunExceptionStore,
    query: LegacyTrainingRunExceptionQuery,
) -> list[LegacyTrainingRunException]:
    return query.apply(store.list())


class LegacyTrainingRunExceptionFactor(Protocol):
    """One step of the legacy training run exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyTrainingRunException, value: float) -> float: ...


@dataclass
class CapLegacyTrainingRunExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyTrainingRunException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyTrainingRunExceptionDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: LegacyTrainingRunException, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumLegacyTrainingRunExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyTrainingRunException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelLegacyTrainingRunExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyTrainingRunException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLegacyTrainingRunExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyTrainingRunException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyTrainingRunExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyTrainingRunException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyTrainingRunExceptionEngine:
    """Runs the legacy training run exception steps in order and keeps a trace of each."""

    steps: list[LegacyTrainingRunExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyTrainingRunException) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[LegacyTrainingRunException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_training_run_exception_engine() -> LegacyTrainingRunExceptionEngine:
    return LegacyTrainingRunExceptionEngine(
        steps=[CapLegacyTrainingRunExceptionAdjuster(cap=49261.0), LegacyTrainingRunExceptionDurationMinutesOffsetAdjuster(weight=0.86), MinimumLegacyTrainingRunExceptionAdjuster(minimum=7.9), LabelLegacyTrainingRunExceptionAdjuster(factors={"west": 1.15}), PercentLegacyTrainingRunExceptionAdjuster(percent=12.1), RoundingLegacyTrainingRunExceptionAdjuster(step=5.0)],
        trace=[],
        floor=4.0,
        ceiling=59318.1,
    )


@dataclass
class LegacyTrainingRunExceptionView:
    """How screens and exports show a legacy training run exception."""

    code: str
    label_text: str
    reviewer_text: str
    summary_text: str
    duration_minutes: str
    retries: str
    rate_text: str
    status_label: str


def to_legacy_training_run_exception_view(item: LegacyTrainingRunException) -> LegacyTrainingRunExceptionView:
    return LegacyTrainingRunExceptionView(
        code=truncate(item.code, 64),
        label_text=item.label,
        reviewer_text=truncate(item.reviewer, 120),
        summary_text=item.summary,
        duration_minutes=str(item.duration_minutes),
        retries=str(item.retries),
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_training_run_exception_views(
    items: list[LegacyTrainingRunException],
) -> list[LegacyTrainingRunExceptionView]:
    views: list[LegacyTrainingRunExceptionView] = []
    for item in items:
        views.append(to_legacy_training_run_exception_view(item))
    return views


def sum_legacy_training_run_exception_view(view: LegacyTrainingRunExceptionView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_retries = int(view.retries)
    parsed_rate = float(view.rate_text)
    return float(parsed_duration_minutes) + float(parsed_retries) + parsed_rate


@dataclass
class LegacyTrainingRunExceptionWorkflow:
    """Moves legacy training run exceptions through their life cycle and keeps a journal of what it did."""

    store: LegacyTrainingRunExceptionStore
    validator: LegacyTrainingRunExceptionValidator
    clock: Clock
    journal: list[str]
    engine: LegacyTrainingRunExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTrainingRunExceptionStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTrainingRunExceptionStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run exception {code} not found")
        result = self.engine.run(item)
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


def new_legacy_training_run_exception_workflow(
    store: LegacyTrainingRunExceptionStore,
    clock: Clock,
) -> LegacyTrainingRunExceptionWorkflow:
    return LegacyTrainingRunExceptionWorkflow(
        store=store,
        validator=default_legacy_training_run_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_training_run_exception_engine(),
    )


def probe_legacy_training_run_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-training-run-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_training_run_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60927.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60927.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_training_run_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_evaluation_adjustments_for_exception(items: list[EvaluationAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_legacy_training_run_exceptions_from_adjustment(
    items: list[EvaluationAdjustment],
) -> list[LegacyTrainingRunException]:
    out: list[LegacyTrainingRunException] = []
    for item in items:
        derived = new_legacy_training_run_exception(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_legacy_training_run_exception(item: LegacyTrainingRunException) -> str:
    return normalize_evaluation_adjustment_code(item.code)
