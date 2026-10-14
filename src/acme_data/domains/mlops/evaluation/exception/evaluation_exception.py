"""Evaluation exceptions: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.targets.training_run_batch import TrainingRunBatch
from acme_data.domains.mlops.training_run.targets.training_run_mapping import normalize_training_run_mapping_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationExceptionStatus(StrEnum):
    """Where a evaluation exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class EvaluationException:
    """A evaluation exception as the evaluation team keeps it."""

    code: str
    label: str
    archived: bool
    segment: str
    timezone: str
    limit: int
    summary: str
    bytes_scanned: int
    window_days: int
    amount: float
    status: EvaluationExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: EvaluationExceptionStatus) -> bool:
        match self.status:
            case EvaluationExceptionStatus.OPEN:
                return next_ == EvaluationExceptionStatus.RESOLVED or next_ == EvaluationExceptionStatus.ARCHIVED
            case EvaluationExceptionStatus.IN_REVIEW:
                return next_ == EvaluationExceptionStatus.RESOLVED or next_ == EvaluationExceptionStatus.ARCHIVED
            case EvaluationExceptionStatus.RESOLVED:
                return next_ == EvaluationExceptionStatus.ARCHIVED
            case EvaluationExceptionStatus.REOPENED:
                return next_ == EvaluationExceptionStatus.ARCHIVED
        return False

    def move_to(self, next_: EvaluationExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'evaluation exception'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.window_days) + self.amount, 2)

    def copy(self) -> EvaluationException:
        return EvaluationException(
            code=self.code,
            label=self.label,
            archived=self.archived,
            segment=self.segment,
            timezone=self.timezone,
            limit=self.limit,
            summary=self.summary,
            bytes_scanned=self.bytes_scanned,
            window_days=self.window_days,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_evaluation_exception(code: str, label: str) -> EvaluationException:
    """Starts a evaluation exception in status open."""
    return EvaluationException(
        code=code,
        label=label,
        archived=False,
        segment="",
        timezone="",
        limit=0,
        summary="",
        bytes_scanned=0,
        window_days=0,
        amount=0.0,
        status=EvaluationExceptionStatus.OPEN,
    )


class EvaluationExceptionRule(Protocol):
    """A rule a evaluation exception must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationException) -> list[str]: ...


@dataclass
class EvaluationExceptionCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationExceptionRequiredCodeRule:
    message: str

    def check(self, item: EvaluationException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationExceptionAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: EvaluationException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is expired"]
        return []


@dataclass
class EvaluationExceptionAmountRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationException) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class EvaluationExceptionBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationException) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationExceptionValidator:
    """Runs every rule of a evaluation exception."""

    rules: list[EvaluationExceptionRule]

    def validate(self, item: EvaluationException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_exception_validator() -> EvaluationExceptionValidator:
    return EvaluationExceptionValidator(
        rules=[EvaluationExceptionCodePrefixRule(prefix="X"), EvaluationExceptionRequiredCodeRule(message="evaluation exception needs an entry"), EvaluationExceptionAllowedTimezoneRule(allowed=[]), EvaluationExceptionAmountRangeRule(min=5.4, max=2667.4), EvaluationExceptionBytesScannedRangeRule(min=64, max=80)],
    )


class EvaluationExceptionStore(Protocol):
    """Keeps evaluation exceptions by code."""

    def find(self, code: str) -> EvaluationException | None: ...

    def save(self, item: EvaluationException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationException]: ...


@dataclass
class MemoryEvaluationExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationException]
    order: list[str]

    def find(self, code: str) -> EvaluationException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationException) -> None:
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

    def list(self) -> list[EvaluationException]:
        out: list[EvaluationException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_exception_store() -> EvaluationExceptionStore:
    return MemoryEvaluationExceptionStore(items={}, order=[])


@dataclass
class CachedEvaluationExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationExceptionStore
    entries: dict[str, EvaluationException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationException]:
        return self.inner.list()


def new_cached_evaluation_exception_store(
    inner: MemoryEvaluationExceptionStore,
    ttl: int,
    clock: Clock,
) -> EvaluationExceptionStore:
    return CachedEvaluationExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationExceptionQuery:
    """Selects evaluation exceptions. Empty fields match all."""

    segment: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationException) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationException]) -> list[EvaluationException]:
        matched: list[EvaluationException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_exceptions(
    store: EvaluationExceptionStore,
    query: EvaluationExceptionQuery,
) -> list[EvaluationException]:
    return query.apply(store.list())


class EvaluationExceptionAdjuster(Protocol):
    """One step of the evaluation exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationException, value: float) -> float: ...


@dataclass
class FlaggedEvaluationExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingEvaluationExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumEvaluationExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapEvaluationExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class EvaluationExceptionEngine:
    """Runs the evaluation exception steps in order and keeps a trace of each."""

    steps: list[EvaluationExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationException) -> float:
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

    def evaluate_all(self, items: list[EvaluationException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_exception_engine(flags: Registry) -> EvaluationExceptionEngine:
    return EvaluationExceptionEngine(
        steps=[FlaggedEvaluationExceptionAdjuster(flags=flags, flag="evaluation-exception-batched", percent=3.2), RoundingEvaluationExceptionAdjuster(step=0.1), MinimumEvaluationExceptionAdjuster(minimum=32.3), CapEvaluationExceptionAdjuster(cap=28420.0)],
        trace=[],
        floor=1.4,
        ceiling=8208.2,
    )


@dataclass
class EvaluationExceptionReport:
    """Totals of evaluation exceptions by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_evaluation_exception_report(
    title: str,
    items: list[EvaluationException],
    clock: Clock,
) -> EvaluationExceptionReport:
    groups: dict[str, list[EvaluationException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[EvaluationException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return EvaluationExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class EvaluationExceptionService:
    """Moves evaluation exceptions through their life cycle and keeps a journal of what it did."""

    store: EvaluationExceptionStore
    validator: EvaluationExceptionValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationExceptionStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationExceptionStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation exception {code} not found")
        result = self.engine.evaluate(item)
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


def new_evaluation_exception_service(
    store: EvaluationExceptionStore,
    clock: Clock,
    flags: Registry,
) -> EvaluationExceptionService:
    return EvaluationExceptionService(
        store=store,
        validator=default_evaluation_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_exception_engine(flags),
    )


def evaluation_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_evaluation_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_evaluation_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_training_run_batches_for_exception(items: list[TrainingRunBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_evaluation_exceptions_from_batch(items: list[TrainingRunBatch]) -> list[EvaluationException]:
    out: list[EvaluationException] = []
    for item in items:
        derived = new_evaluation_exception(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_evaluation_exception(item: EvaluationException) -> str:
    return normalize_training_run_mapping_code(item.code)
