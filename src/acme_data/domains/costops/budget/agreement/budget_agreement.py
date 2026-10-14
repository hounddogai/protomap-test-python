"""Budget agreements: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.snapshot.budget_quota import normalize_budget_quota_code
from acme_data.domains.costops.budget.snapshot.budget_snapshot import BudgetSnapshot
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BudgetAgreementStatus(StrEnum):
    """Where a budget agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BudgetAgreement:
    """A budget agreement. Its code is unique within a tenant."""

    code: str
    title: str
    category: str
    region: str
    minimum: float
    ends_at: int
    contact_email: str
    drift: float
    job_id: str
    status: BudgetAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BudgetAgreementStatus) -> bool:
        match self.status:
            case BudgetAgreementStatus.IDLE:
                match next_:
                    case BudgetAgreementStatus.WARMING | BudgetAgreementStatus.READY:
                        return True
                return False
            case BudgetAgreementStatus.WARMING:
                return next_ == BudgetAgreementStatus.READY
            case BudgetAgreementStatus.READY:
                return next_ == BudgetAgreementStatus.DRAINING or next_ == BudgetAgreementStatus.STOPPED
            case BudgetAgreementStatus.DRAINING:
                match next_:
                    case BudgetAgreementStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_total(self) -> float:
        return round(self.minimum * float(self.ends_at), 2)

    def copy(self) -> BudgetAgreement:
        return BudgetAgreement(
            code=self.code,
            title=self.title,
            category=self.category,
            region=self.region,
            minimum=self.minimum,
            ends_at=self.ends_at,
            contact_email=self.contact_email,
            drift=self.drift,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_budget_agreement(code: str, title: str) -> BudgetAgreement:
    """Starts a budget agreement in status idle."""
    return BudgetAgreement(
        code=code,
        title=title,
        category="",
        region="",
        minimum=0.0,
        ends_at=0,
        contact_email="",
        drift=0.0,
        job_id="",
        status=BudgetAgreementStatus.IDLE,
    )


class BudgetAgreementRule(Protocol):
    """A rule a budget agreement must pass. Check returns its problems, or none."""

    def check(self, item: BudgetAgreement) -> list[str]: ...


@dataclass
class BudgetAgreementMinimumRangeRule:
    min: float
    max: float

    def check(self, item: BudgetAgreement) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetAgreementEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: BudgetAgreement) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetAgreementTitleLengthRule:
    max_length: int

    def check(self, item: BudgetAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetAgreementDriftRangeRule:
    min: float
    max: float

    def check(self, item: BudgetAgreement) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class BudgetAgreementCodePrefixRule:
    prefix: str

    def check(self, item: BudgetAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetAgreementValidator:
    """Runs every rule of a budget agreement."""

    rules: list[BudgetAgreementRule]

    def validate(self, item: BudgetAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_agreement_validator() -> BudgetAgreementValidator:
    return BudgetAgreementValidator(
        rules=[BudgetAgreementMinimumRangeRule(min=6.9, max=1635.0), BudgetAgreementEndsAtRangeRule(min=120, max=1000), BudgetAgreementTitleLengthRule(max_length=80), BudgetAgreementDriftRangeRule(min=9.5, max=3592.0), BudgetAgreementCodePrefixRule(prefix="ACM")],
    )


class BudgetAgreementFactor(Protocol):
    """One step of the budget agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetAgreement, value: float) -> float: ...


@dataclass
class CapBudgetAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBudgetAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBudgetAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryBudgetAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: BudgetAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBudgetAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BudgetAgreementEngine:
    """Runs the budget agreement steps in order and keeps a trace of each."""

    steps: list[BudgetAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BudgetAgreement) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_budget_agreement_engine() -> BudgetAgreementEngine:
    return BudgetAgreementEngine(
        steps=[CapBudgetAgreementAdjuster(cap=15080.0), PercentBudgetAgreementAdjuster(percent=-5.9), TieredBudgetAgreementAdjuster(bounds=[4224.0, 4903.0, 9252.0, 9676.0], rates=[1.13, 0.94, 0.87, 1.15]), CategoryBudgetAgreementAdjuster(factors={"retail": 1.06, "north": 0.8}), RoundingBudgetAgreementAdjuster(step=0.1)],
        trace=[],
        floor=2.3,
        ceiling=71522.7,
    )


def budget_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81300.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81300.0:
            break
        spent += amount
        accepted += 1
    return accepted


def budget_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_budget_snapshots_for_agreement(items: list[BudgetSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_budget_agreements_from_snapshot(items: list[BudgetSnapshot]) -> list[BudgetAgreement]:
    out: list[BudgetAgreement] = []
    for item in items:
        derived = new_budget_agreement(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_budget_agreement(item: BudgetAgreement) -> str:
    return normalize_budget_quota_code(item.code)
