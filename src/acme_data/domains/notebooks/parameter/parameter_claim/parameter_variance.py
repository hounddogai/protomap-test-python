"""Parameter variances: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.checkpoint.notebook_exception import (
    NotebookException,
    classify_notebook_exception,
)
from acme_data.domains.notebooks.parameter.draft.parameter_draft import ParameterDraft, classify_parameter_draft
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ParameterVarianceStatus(StrEnum):
    """Where a parameter variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ParameterVariance:
    """One parameter variance, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    category: str
    maximum: float
    label: str
    reviewer: str
    partition: str
    minimum: float
    ceiling: float
    status: ParameterVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ParameterVarianceStatus) -> bool:
        match self.status:
            case ParameterVarianceStatus.NEW:
                return next_ == ParameterVarianceStatus.QUEUED or next_ == ParameterVarianceStatus.DONE
            case ParameterVarianceStatus.QUEUED:
                return next_ == ParameterVarianceStatus.FAILED
            case ParameterVarianceStatus.RUNNING:
                match next_:
                    case ParameterVarianceStatus.DONE | ParameterVarianceStatus.FAILED:
                        return True
                return False
            case ParameterVarianceStatus.DONE:
                return next_ == ParameterVarianceStatus.FAILED
        return False

    def move_to(self, next_: ParameterVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(self.maximum - self.minimum, 2)

    def copy(self) -> ParameterVariance:
        return ParameterVariance(
            code=self.code,
            name=self.name,
            locale=self.locale,
            category=self.category,
            maximum=self.maximum,
            label=self.label,
            reviewer=self.reviewer,
            partition=self.partition,
            minimum=self.minimum,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_parameter_variance(code: str, name: str) -> ParameterVariance:
    """Starts a parameter variance in status new."""
    return ParameterVariance(
        code=code,
        name=name,
        locale="",
        category="",
        maximum=0.0,
        label="",
        reviewer="",
        partition="",
        minimum=0.0,
        ceiling=0.0,
        status=ParameterVarianceStatus.NEW,
    )


class ParameterVarianceAdjuster(Protocol):
    """One step of the parameter variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterVariance, value: float) -> float: ...


@dataclass
class PercentParameterVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapParameterVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ParameterVarianceEngine:
    """Runs the parameter variance steps in order and keeps a trace of each."""

    steps: list[ParameterVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ParameterVariance) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ParameterVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_parameter_variance_engine() -> ParameterVarianceEngine:
    return ParameterVarianceEngine(
        steps=[PercentParameterVarianceAdjuster(percent=24.1), TieredParameterVarianceAdjuster(bounds=[3002.0, 3966.0], rates=[0.91, 0.97]), CapParameterVarianceAdjuster(cap=2424.0)],
        trace=[],
        floor=0.4,
        ceiling=42181.2,
    )


def parameter_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def parameter_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_parameter_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def parameter_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63731.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63731.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_parameter_drafts_for_variance(items: list[ParameterDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_parameter_variances_from_draft(items: list[ParameterDraft]) -> list[ParameterVariance]:
    out: list[ParameterVariance] = []
    for item in items:
        derived = new_parameter_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_parameter_variance(item: ParameterVariance) -> str:
    return classify_parameter_draft(item.adjusted_total())


def summarize_notebook_exceptions_for_variance(items: list[NotebookException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_parameter_variances_from_exception(items: list[NotebookException]) -> list[ParameterVariance]:
    out: list[ParameterVariance] = []
    for item in items:
        derived = new_parameter_variance(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_parameter_variance(item: ParameterVariance) -> str:
    return classify_notebook_exception(item.adjusted_total())
