"""Regional evaluation exceptions: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.run_review.batched_training_run_batch import (
    BatchedTrainingRunBatch,
    normalize_batched_training_run_batch_code,
)
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalEvaluationExceptionStatus(StrEnum):
    """Where a regional evaluation exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalEvaluationException:
    """A regional evaluation exception. Its code is unique within a tenant."""

    code: str
    name: str
    phone: str
    archived: bool
    title: str
    capacity: int
    revision: int
    null_ratio: float
    accuracy: float
    status: RegionalEvaluationExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalEvaluationExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalEvaluationExceptionStatus) -> bool:
        match self.status:
            case RegionalEvaluationExceptionStatus.PROPOSED:
                return next_ == RegionalEvaluationExceptionStatus.APPROVED or next_ == RegionalEvaluationExceptionStatus.WITHDRAWN
            case RegionalEvaluationExceptionStatus.APPROVED:
                match next_:
                    case RegionalEvaluationExceptionStatus.WITHDRAWN:
                        return True
                return False
            case RegionalEvaluationExceptionStatus.REJECTED:
                match next_:
                    case RegionalEvaluationExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalEvaluationExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional evaluation exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(self.accuracy - self.null_ratio, 2)

    def copy(self) -> RegionalEvaluationException:
        return RegionalEvaluationException(
            code=self.code,
            name=self.name,
            phone=self.phone,
            archived=self.archived,
            title=self.title,
            capacity=self.capacity,
            revision=self.revision,
            null_ratio=self.null_ratio,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_evaluation_exception(code: str, name: str) -> RegionalEvaluationException:
    """Starts a regional evaluation exception in status proposed."""
    return RegionalEvaluationException(
        code=code,
        name=name,
        phone="",
        archived=False,
        title="",
        capacity=0,
        revision=0,
        null_ratio=0.0,
        accuracy=0.0,
        status=RegionalEvaluationExceptionStatus.PROPOSED,
    )


class RegionalEvaluationExceptionRule(Protocol):
    """A rule a regional evaluation exception must pass. Check returns its problems, or none."""

    def check(self, item: RegionalEvaluationException) -> list[str]: ...


@dataclass
class RegionalEvaluationExceptionAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalEvaluationException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class RegionalEvaluationExceptionRequiredCodeRule:
    message: str

    def check(self, item: RegionalEvaluationException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalEvaluationExceptionCodeLengthRule:
    max_length: int

    def check(self, item: RegionalEvaluationException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalEvaluationExceptionArchivedGuardRule:
    limit: int

    def check(self, item: RegionalEvaluationException) -> list[str]:
        if item.archived and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while archived"]
        return []


@dataclass
class RegionalEvaluationExceptionValidator:
    """Runs every rule of a regional evaluation exception."""

    rules: list[RegionalEvaluationExceptionRule]

    def validate(self, item: RegionalEvaluationException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalEvaluationException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalEvaluationException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_evaluation_exception_validator() -> RegionalEvaluationExceptionValidator:
    return RegionalEvaluationExceptionValidator(
        rules=[RegionalEvaluationExceptionAllowedCodeRule(allowed=[]), RegionalEvaluationExceptionRequiredCodeRule(message="regional evaluation exception needs a value"), RegionalEvaluationExceptionCodeLengthRule(max_length=80), RegionalEvaluationExceptionArchivedGuardRule(limit=32)],
    )


class RegionalEvaluationExceptionModifier(Protocol):
    """One step of the regional evaluation exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalEvaluationException, value: float) -> float: ...


@dataclass
class RoundingRegionalEvaluationExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalEvaluationException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalEvaluationExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalEvaluationException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalEvaluationExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalEvaluationException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRegionalEvaluationExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalEvaluationException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalEvaluationExceptionEngine:
    """Runs the regional evaluation exception steps in order and keeps a trace of each."""

    steps: list[RegionalEvaluationExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalEvaluationException) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalEvaluationException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_evaluation_exception_engine() -> RegionalEvaluationExceptionEngine:
    return RegionalEvaluationExceptionEngine(
        steps=[RoundingRegionalEvaluationExceptionAdjuster(step=0.25), MinimumRegionalEvaluationExceptionAdjuster(minimum=15.3), CapRegionalEvaluationExceptionAdjuster(cap=24091.0), PercentRegionalEvaluationExceptionAdjuster(percent=-9.6)],
        trace=[],
        floor=3.2,
        ceiling=48716.7,
    )


@dataclass
class RegionalEvaluationExceptionView:
    """How screens and exports show a regional evaluation exception."""

    code: str
    name: str
    phone: str
    archived: str
    title_text: str
    capacity: str
    revision_text: str
    null_ratio: str
    accuracy: str
    status_label: str


def to_regional_evaluation_exception_view(item: RegionalEvaluationException) -> RegionalEvaluationExceptionView:
    return RegionalEvaluationExceptionView(
        code=item.code,
        name=truncate(item.name, 64),
        phone=item.phone,
        archived=f"{item.archived}",
        title_text=item.title,
        capacity=str(item.capacity),
        revision_text=str(item.revision),
        null_ratio=format(item.null_ratio, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_evaluation_exception_views(
    items: list[RegionalEvaluationException],
) -> list[RegionalEvaluationExceptionView]:
    views: list[RegionalEvaluationExceptionView] = []
    for item in items:
        views.append(to_regional_evaluation_exception_view(item))
    return views


def sum_regional_evaluation_exception_view(view: RegionalEvaluationExceptionView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_revision = int(view.revision_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_capacity) + float(parsed_revision) + parsed_null_ratio


def probe_regional_evaluation_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-evaluation-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_evaluation_exception(score: float) -> str:
    """Names the band a regional evaluation exception score falls in."""
    if score < 18.6:
        return "medium"
    if score < 39.0:
        return "watch"
    return "low"


def summarize_batched_training_run_batches_for_exception(items: list[BatchedTrainingRunBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_regional_evaluation_exceptions_from_batch(
    items: list[BatchedTrainingRunBatch],
) -> list[RegionalEvaluationException]:
    out: list[RegionalEvaluationException] = []
    for item in items:
        derived = new_regional_evaluation_exception(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_regional_evaluation_exception(item: RegionalEvaluationException) -> str:
    return normalize_batched_training_run_batch_code(item.code)
