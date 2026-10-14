"""Consumer lag proposals: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ConsumerLagProposalStatus(StrEnum):
    """Where a consumer lag proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsumerLagProposal:
    """One consumer lag proposal, with what the planners need to act on it."""

    code: str
    label: str
    attempts: int
    freshness_hours: int
    amount: float
    retries: int
    partition: str
    currency: str
    status: ConsumerLagProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagProposalStatus) -> bool:
        match self.status:
            case ConsumerLagProposalStatus.DRAFT:
                return next_ == ConsumerLagProposalStatus.PENDING
            case ConsumerLagProposalStatus.PENDING:
                return next_ == ConsumerLagProposalStatus.SUSPENDED or next_ == ConsumerLagProposalStatus.CLOSED
            case ConsumerLagProposalStatus.ACTIVE:
                match next_:
                    case ConsumerLagProposalStatus.SUSPENDED:
                        return True
                return False
            case ConsumerLagProposalStatus.SUSPENDED:
                match next_:
                    case ConsumerLagProposalStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(self.amount + float(self.freshness_hours), 2)

    def copy(self) -> ConsumerLagProposal:
        return ConsumerLagProposal(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            retries=self.retries,
            partition=self.partition,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consumer_lag_proposal(code: str, label: str) -> ConsumerLagProposal:
    """Starts a consumer lag proposal in status draft."""
    return ConsumerLagProposal(
        code=code,
        label=label,
        attempts=0,
        freshness_hours=0,
        amount=0.0,
        retries=0,
        partition="",
        currency="",
        status=ConsumerLagProposalStatus.DRAFT,
    )


class ConsumerLagProposalRule(Protocol):
    """A rule a consumer lag proposal must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagProposal) -> list[str]: ...


@dataclass
class ConsumerLagProposalPartitionLengthRule:
    max_length: int

    def check(self, item: ConsumerLagProposal) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagProposalRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagProposal) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsumerLagProposalCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagProposalRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagProposalAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagProposal) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagProposalValidator:
    """Runs every rule of a consumer lag proposal."""

    rules: list[ConsumerLagProposalRule]

    def validate(self, item: ConsumerLagProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_proposal_validator() -> ConsumerLagProposalValidator:
    return ConsumerLagProposalValidator(
        rules=[ConsumerLagProposalPartitionLengthRule(max_length=3600), ConsumerLagProposalRetriesRangeRule(min=3600, max=3600), ConsumerLagProposalCodePrefixRule(prefix="Q"), ConsumerLagProposalRequiredCodeRule(message="consumer lag proposal needs a value"), ConsumerLagProposalAttemptsRangeRule(min=32, max=80)],
    )


class ConsumerLagProposalFactor(Protocol):
    """One step of the consumer lag proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagProposal, value: float) -> float: ...


@dataclass
class MinimumConsumerLagProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentConsumerLagProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsumerLagProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsumerLagProposalRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ConsumerLagProposal, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class CapConsumerLagProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingConsumerLagProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsumerLagProposalEngine:
    """Runs the consumer lag proposal steps in order and keeps a trace of each."""

    steps: list[ConsumerLagProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsumerLagProposal) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consumer_lag_proposal_engine() -> ConsumerLagProposalEngine:
    return ConsumerLagProposalEngine(
        steps=[MinimumConsumerLagProposalAdjuster(minimum=40.6), PercentConsumerLagProposalAdjuster(percent=3.6), TieredConsumerLagProposalAdjuster(bounds=[5497.0, 5976.0], rates=[0.99, 0.85]), ConsumerLagProposalRetriesOffsetAdjuster(weight=1.77), CapConsumerLagProposalAdjuster(cap=48318.0), RoundingConsumerLagProposalAdjuster(step=0.5)],
        trace=[],
        floor=1.3,
        ceiling=2698.2,
    )


@dataclass
class ConsumerLagProposalView:
    """How screens and exports show a consumer lag proposal."""

    code_text: str
    label_text: str
    attempts_text: str
    freshness_hours: str
    amount: str
    retries_text: str
    partition: str
    currency: str
    status_label: str


def to_consumer_lag_proposal_view(item: ConsumerLagProposal) -> ConsumerLagProposalView:
    return ConsumerLagProposalView(
        code_text=truncate(item.code, 40),
        label_text=item.label,
        attempts_text=str(item.attempts),
        freshness_hours=str(item.freshness_hours),
        amount=format(item.amount, ".2f"),
        retries_text=str(item.retries),
        partition=truncate(item.partition, 64),
        currency=truncate(item.currency, 120),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_proposal_views(items: list[ConsumerLagProposal]) -> list[ConsumerLagProposalView]:
    views: list[ConsumerLagProposalView] = []
    for item in items:
        views.append(to_consumer_lag_proposal_view(item))
    return views


def sum_consumer_lag_proposal_view(view: ConsumerLagProposalView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_amount = float(view.amount)
    return float(parsed_attempts) + float(parsed_freshness_hours) + parsed_amount


def consumer_lag_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def consumer_lag_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36220.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36220.0:
            break
        spent += amount
        accepted += 1
    return accepted
