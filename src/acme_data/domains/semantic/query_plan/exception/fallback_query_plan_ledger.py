"""Fallback query plan ledgers: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackQueryPlanLedgerStatus(StrEnum):
    """Where a fallback query plan ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackQueryPlanLedger:
    """A fallback query plan ledger. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    priority: int
    attempts: int
    weight: float
    attributes: dict[str, str]
    reviewer: str
    status: FallbackQueryPlanLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryPlanLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryPlanLedgerStatus) -> bool:
        match self.status:
            case FallbackQueryPlanLedgerStatus.IDLE:
                return next_ == FallbackQueryPlanLedgerStatus.STOPPED
            case FallbackQueryPlanLedgerStatus.WARMING:
                return next_ == FallbackQueryPlanLedgerStatus.READY or next_ == FallbackQueryPlanLedgerStatus.DRAINING
            case FallbackQueryPlanLedgerStatus.READY:
                match next_:
                    case FallbackQueryPlanLedgerStatus.DRAINING | FallbackQueryPlanLedgerStatus.STOPPED:
                        return True
                return False
            case FallbackQueryPlanLedgerStatus.DRAINING:
                match next_:
                    case FallbackQueryPlanLedgerStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQueryPlanLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query plan ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback query plan ledger'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(self.weight * float(self.priority), 2)

    def copy(self) -> FallbackQueryPlanLedger:
        return FallbackQueryPlanLedger(
            code=self.code,
            name=self.name,
            amount=self.amount,
            priority=self.priority,
            attempts=self.attempts,
            weight=self.weight,
            attributes=self.attributes,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_query_plan_ledger(code: str, name: str) -> FallbackQueryPlanLedger:
    """Starts a fallback query plan ledger in status idle."""
    return FallbackQueryPlanLedger(
        code=code,
        name=name,
        amount=0.0,
        priority=0,
        attempts=0,
        weight=0.0,
        attributes={},
        reviewer="",
        status=FallbackQueryPlanLedgerStatus.IDLE,
    )


class FallbackQueryPlanLedgerRule(Protocol):
    """A rule a fallback query plan ledger must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryPlanLedger) -> list[str]: ...


@dataclass
class FallbackQueryPlanLedgerNameLengthRule:
    max_length: int

    def check(self, item: FallbackQueryPlanLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryPlanLedgerAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: FallbackQueryPlanLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is out of range"]
        return []


@dataclass
class FallbackQueryPlanLedgerRequiredNameRule:
    message: str

    def check(self, item: FallbackQueryPlanLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryPlanLedgerRequiredCodeRule:
    message: str

    def check(self, item: FallbackQueryPlanLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryPlanLedgerValidator:
    """Runs every rule of a fallback query plan ledger."""

    rules: list[FallbackQueryPlanLedgerRule]

    def validate(self, item: FallbackQueryPlanLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackQueryPlanLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryPlanLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_plan_ledger_validator() -> FallbackQueryPlanLedgerValidator:
    return FallbackQueryPlanLedgerValidator(
        rules=[FallbackQueryPlanLedgerNameLengthRule(max_length=64), FallbackQueryPlanLedgerAllowedReviewerRule(allowed=["manual"]), FallbackQueryPlanLedgerRequiredNameRule(message="fallback query plan ledger needs a value"), FallbackQueryPlanLedgerRequiredCodeRule(message="fallback query plan ledger needs a value")],
    )


class FallbackQueryPlanLedgerFactor(Protocol):
    """One step of the fallback query plan ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackQueryPlanLedger, value: float) -> float: ...


@dataclass
class NameFallbackQueryPlanLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackQueryPlanLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackQueryPlanLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackQueryPlanLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackQueryPlanLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackQueryPlanLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackQueryPlanLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackQueryPlanLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentFallbackQueryPlanLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackQueryPlanLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackQueryPlanLedgerEngine:
    """Runs the fallback query plan ledger steps in order and keeps a trace of each."""

    steps: list[FallbackQueryPlanLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackQueryPlanLedger) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackQueryPlanLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_query_plan_ledger_engine(flags: Registry) -> FallbackQueryPlanLedgerEngine:
    return FallbackQueryPlanLedgerEngine(
        steps=[NameFallbackQueryPlanLedgerAdjuster(factors={"retail": 0.84, "online": 0.97, "south": 1.29}), TieredFallbackQueryPlanLedgerAdjuster(bounds=[3308.0, 7995.0], rates=[0.89, 0.92]), FlaggedFallbackQueryPlanLedgerAdjuster(flags=flags, flag="fallback-query-plan-ledger-default", percent=-5.2), MinimumFallbackQueryPlanLedgerAdjuster(minimum=35.7), PercentFallbackQueryPlanLedgerAdjuster(percent=1.2)],
        trace=[],
        floor=0.5,
        ceiling=19101.6,
    )


@dataclass
class FallbackQueryPlanLedgerView:
    """How screens and exports show a fallback query plan ledger."""

    code: str
    name: str
    amount_text: str
    priority: str
    attempts_text: str
    weight: str
    reviewer_text: str
    status_label: str


def to_fallback_query_plan_ledger_view(item: FallbackQueryPlanLedger) -> FallbackQueryPlanLedgerView:
    return FallbackQueryPlanLedgerView(
        code=item.code,
        name=truncate(item.name, 64),
        amount_text=format(item.amount, ".2f"),
        priority=str(item.priority),
        attempts_text=str(item.attempts),
        weight=format(item.weight, ".2f"),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_query_plan_ledger_views(items: list[FallbackQueryPlanLedger]) -> list[FallbackQueryPlanLedgerView]:
    views: list[FallbackQueryPlanLedgerView] = []
    for item in items:
        views.append(to_fallback_query_plan_ledger_view(item))
    return views


def sum_fallback_query_plan_ledger_view(view: FallbackQueryPlanLedgerView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_priority = int(view.priority)
    parsed_attempts = int(view.attempts_text)
    return parsed_amount + float(parsed_priority) + float(parsed_attempts)


def fallback_query_plan_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_fallback_query_plan_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-query-plan-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
