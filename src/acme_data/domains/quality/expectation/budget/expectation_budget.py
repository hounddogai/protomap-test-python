"""Expectation budgets: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExpectationBudgetStatus(StrEnum):
    """Where a expectation budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExpectationBudget:
    """A expectation budget. Its code is unique within a tenant."""

    code: str
    label: str
    checksum: str
    region: str
    unit: str
    score: float
    model_id: str
    bytes_scanned: int
    name: str
    updated_at: int
    status: ExpectationBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExpectationBudgetStatus) -> bool:
        match self.status:
            case ExpectationBudgetStatus.IDLE:
                match next_:
                    case ExpectationBudgetStatus.WARMING | ExpectationBudgetStatus.READY:
                        return True
                return False
            case ExpectationBudgetStatus.WARMING:
                match next_:
                    case ExpectationBudgetStatus.STOPPED:
                        return True
                return False
            case ExpectationBudgetStatus.READY:
                match next_:
                    case ExpectationBudgetStatus.DRAINING | ExpectationBudgetStatus.STOPPED:
                        return True
                return False
            case ExpectationBudgetStatus.DRAINING:
                return next_ == ExpectationBudgetStatus.STOPPED
        return False

    def move_to(self, next_: ExpectationBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'expectation budget'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) + self.score, 2)

    def copy(self) -> ExpectationBudget:
        return ExpectationBudget(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            region=self.region,
            unit=self.unit,
            score=self.score,
            model_id=self.model_id,
            bytes_scanned=self.bytes_scanned,
            name=self.name,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_expectation_budget(code: str, label: str) -> ExpectationBudget:
    """Starts a expectation budget in status idle."""
    return ExpectationBudget(
        code=code,
        label=label,
        checksum="",
        region="",
        unit="",
        score=0.0,
        model_id="",
        bytes_scanned=0,
        name="",
        updated_at=0,
        status=ExpectationBudgetStatus.IDLE,
    )


class ExpectationBudgetRule(Protocol):
    """A rule a expectation budget must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationBudget) -> list[str]: ...


@dataclass
class ExpectationBudgetRequiredChecksumRule:
    message: str

    def check(self, item: ExpectationBudget) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationBudgetLabelLengthRule:
    max_length: int

    def check(self, item: ExpectationBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationBudgetCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationBudgetRequiredCodeRule:
    message: str

    def check(self, item: ExpectationBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationBudgetRegionLengthRule:
    max_length: int

    def check(self, item: ExpectationBudget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationBudgetRequiredRegionRule:
    message: str

    def check(self, item: ExpectationBudget) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationBudgetValidator:
    """Runs every rule of a expectation budget."""

    rules: list[ExpectationBudgetRule]

    def validate(self, item: ExpectationBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_budget_validator() -> ExpectationBudgetValidator:
    return ExpectationBudgetValidator(
        rules=[ExpectationBudgetRequiredChecksumRule(message="expectation budget needs a value"), ExpectationBudgetLabelLengthRule(max_length=255), ExpectationBudgetCodePrefixRule(prefix="X"), ExpectationBudgetRequiredCodeRule(message="expectation budget needs this field"), ExpectationBudgetRegionLengthRule(max_length=16), ExpectationBudgetRequiredRegionRule(message="expectation budget needs an entry")],
    )


class ExpectationBudgetAdjuster(Protocol):
    """One step of the expectation budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationBudget, value: float) -> float: ...


@dataclass
class FlaggedExpectationBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExpectationBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExpectationBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExpectationBudgetScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ExpectationBudget, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class ExpectationBudgetEngine:
    """Runs the expectation budget steps in order and keeps a trace of each."""

    steps: list[ExpectationBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationBudget) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ExpectationBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_budget_engine(flags: Registry) -> ExpectationBudgetEngine:
    return ExpectationBudgetEngine(
        steps=[FlaggedExpectationBudgetAdjuster(flags=flags, flag="expectation-budget-strict", percent=4.4), RoundingExpectationBudgetAdjuster(step=5.0), TieredExpectationBudgetAdjuster(bounds=[779.0, 4269.0], rates=[0.8, 1.04]), ExpectationBudgetScoreOffsetAdjuster(weight=0.54)],
        trace=[],
        floor=0.8,
        ceiling=34272.7,
    )


@dataclass
class ExpectationBudgetView:
    """How screens and exports show a expectation budget."""

    code: str
    label: str
    checksum_text: str
    region: str
    unit: str
    score_text: str
    model_id_text: str
    bytes_scanned: str
    name: str
    updated_at: str
    status_label: str


def to_expectation_budget_view(item: ExpectationBudget) -> ExpectationBudgetView:
    return ExpectationBudgetView(
        code=item.code,
        label=truncate(item.label, 40),
        checksum_text=truncate(item.checksum, 120),
        region=item.region,
        unit=item.unit,
        score_text=format(item.score, ".2f"),
        model_id_text=item.model_id,
        bytes_scanned=str(item.bytes_scanned),
        name=item.name,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_budget_views(items: list[ExpectationBudget]) -> list[ExpectationBudgetView]:
    views: list[ExpectationBudgetView] = []
    for item in items:
        views.append(to_expectation_budget_view(item))
    return views


def sum_expectation_budget_view(view: ExpectationBudgetView) -> float:
    parsed_score = float(view.score_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_updated_at = int(view.updated_at)
    return parsed_score + float(parsed_bytes_scanned) + float(parsed_updated_at)


def expectation_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_expectation_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def expectation_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17125.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17125.0:
            break
        spent += amount
        accepted += 1
    return accepted
