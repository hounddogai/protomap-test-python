"""Batched steward claims: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class BatchedStewardClaimStatus(StrEnum):
    """Where a batched steward claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedStewardClaim:
    """The record of a batched steward claim and its current status."""

    code: str
    title: str
    created_at: int
    budget: float
    notes: str
    currency: str
    maximum: float
    cost: float
    attempts: int
    status: BatchedStewardClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedStewardClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedStewardClaimStatus) -> bool:
        match self.status:
            case BatchedStewardClaimStatus.NEW:
                return next_ == BatchedStewardClaimStatus.QUEUED
            case BatchedStewardClaimStatus.QUEUED:
                return next_ == BatchedStewardClaimStatus.DONE or next_ == BatchedStewardClaimStatus.FAILED
            case BatchedStewardClaimStatus.RUNNING:
                return next_ == BatchedStewardClaimStatus.DONE or next_ == BatchedStewardClaimStatus.FAILED
            case BatchedStewardClaimStatus.DONE:
                return next_ == BatchedStewardClaimStatus.FAILED
        return False

    def move_to(self, next_: BatchedStewardClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched steward claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_exposure(self) -> float:
        return round(self.cost - self.maximum, 2)

    def copy(self) -> BatchedStewardClaim:
        return BatchedStewardClaim(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            budget=self.budget,
            notes=self.notes,
            currency=self.currency,
            maximum=self.maximum,
            cost=self.cost,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_steward_claim(code: str, title: str) -> BatchedStewardClaim:
    """Starts a batched steward claim in status new."""
    return BatchedStewardClaim(
        code=code,
        title=title,
        created_at=0,
        budget=0.0,
        notes="",
        currency="",
        maximum=0.0,
        cost=0.0,
        attempts=0,
        status=BatchedStewardClaimStatus.NEW,
    )


class BatchedStewardClaimRule(Protocol):
    """A rule a batched steward claim must pass. Check returns its problems, or none."""

    def check(self, item: BatchedStewardClaim) -> list[str]: ...


@dataclass
class BatchedStewardClaimCurrencyLengthRule:
    max_length: int

    def check(self, item: BatchedStewardClaim) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStewardClaimRequiredCurrencyRule:
    message: str

    def check(self, item: BatchedStewardClaim) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedStewardClaimCodeLengthRule:
    max_length: int

    def check(self, item: BatchedStewardClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStewardClaimRequiredTitleRule:
    message: str

    def check(self, item: BatchedStewardClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedStewardClaimValidator:
    """Runs every rule of a batched steward claim."""

    rules: list[BatchedStewardClaimRule]

    def validate(self, item: BatchedStewardClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedStewardClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedStewardClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_steward_claim_validator() -> BatchedStewardClaimValidator:
    return BatchedStewardClaimValidator(
        rules=[BatchedStewardClaimCurrencyLengthRule(max_length=1000), BatchedStewardClaimRequiredCurrencyRule(message="batched steward claim needs an entry"), BatchedStewardClaimCodeLengthRule(max_length=80), BatchedStewardClaimRequiredTitleRule(message="batched steward claim needs a value")],
    )


class BatchedStewardClaimAdjuster(Protocol):
    """One step of the batched steward claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedStewardClaim, value: float) -> float: ...


@dataclass
class RoundingBatchedStewardClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedStewardClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBatchedStewardClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedStewardClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedStewardClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedStewardClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedBatchedStewardClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedStewardClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedStewardClaimBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: BatchedStewardClaim, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class TitleBatchedStewardClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedStewardClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedStewardClaimEngine:
    """Runs the batched steward claim steps in order and keeps a trace of each."""

    steps: list[BatchedStewardClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedStewardClaim) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedStewardClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_steward_claim_engine(flags: Registry) -> BatchedStewardClaimEngine:
    return BatchedStewardClaimEngine(
        steps=[RoundingBatchedStewardClaimAdjuster(step=1.0), PercentBatchedStewardClaimAdjuster(percent=6.9), TieredBatchedStewardClaimAdjuster(bounds=[454.0, 1750.0, 2873.0, 9513.0], rates=[0.88, 0.87, 1.11, 0.82]), FlaggedBatchedStewardClaimAdjuster(flags=flags, flag="batched-steward-claim-legacy", percent=9.5), BatchedStewardClaimBudgetOffsetAdjuster(weight=1.53), TitleBatchedStewardClaimAdjuster(factors={"east": 0.93, "online": 1.14, "west": 0.85})],
        trace=[],
        floor=0.0,
        ceiling=20270.3,
    )


@dataclass
class BatchedStewardClaimView:
    """How screens and exports show a batched steward claim."""

    code_text: str
    title: str
    created_at: str
    budget: str
    notes_text: str
    currency: str
    maximum: str
    cost_text: str
    attempts_text: str
    status_label: str


def to_batched_steward_claim_view(item: BatchedStewardClaim) -> BatchedStewardClaimView:
    return BatchedStewardClaimView(
        code_text=item.code,
        title=truncate(item.title, 64),
        created_at=str(item.created_at),
        budget=format(item.budget, ".2f"),
        notes_text=item.notes,
        currency=item.currency,
        maximum=format(item.maximum, ".2f"),
        cost_text=format(item.cost, ".2f"),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_batched_steward_claim_views(items: list[BatchedStewardClaim]) -> list[BatchedStewardClaimView]:
    views: list[BatchedStewardClaimView] = []
    for item in items:
        views.append(to_batched_steward_claim_view(item))
    return views


def sum_batched_steward_claim_view(view: BatchedStewardClaimView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_budget = float(view.budget)
    parsed_maximum = float(view.maximum)
    return float(parsed_created_at) + parsed_budget + parsed_maximum


def classify_batched_steward_claim(score: float) -> str:
    """Names the band a batched steward claim score falls in."""
    if score < 22.8:
        return "low"
    if score < 33.7:
        return "elevated"
    if score < 94.3:
        return "watch"
    if score < 95.9:
        return "medium"
    return "ok"


def batched_steward_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_steward_claim_code(code: str) -> str:
    """Puts a batched steward claim code in its canonical BSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BSC-"):
        return clean
    return f"BSC-{clean.replace(' ', '-')}"
