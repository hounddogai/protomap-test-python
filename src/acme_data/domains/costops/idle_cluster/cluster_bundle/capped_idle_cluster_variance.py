"""Capped idle cluster variances: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.chargeback_summary.chargeback_profile import ChargebackProfile
from acme_data.domains.costops.chargeback.chargeback_summary.tiered_chargeback_estimate import (
    normalize_tiered_chargeback_estimate_code,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedIdleClusterVarianceStatus(StrEnum):
    """Where a capped idle cluster variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedIdleClusterVariance:
    """A capped idle cluster variance as the idle cluster team keeps it."""

    code: str
    label: str
    minimum: float
    retries: int
    category: str
    quantity: int
    discount: float
    pinned: bool
    status: CappedIdleClusterVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIdleClusterVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedIdleClusterVarianceStatus) -> bool:
        match self.status:
            case CappedIdleClusterVarianceStatus.CREATED:
                return next_ == CappedIdleClusterVarianceStatus.PUBLISHED
            case CappedIdleClusterVarianceStatus.VALIDATED:
                match next_:
                    case CappedIdleClusterVarianceStatus.PUBLISHED | CappedIdleClusterVarianceStatus.RETIRED:
                        return True
                return False
            case CappedIdleClusterVarianceStatus.PUBLISHED:
                return next_ == CappedIdleClusterVarianceStatus.RETIRED
        return False

    def move_to(self, next_: CappedIdleClusterVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped idle cluster variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped idle cluster variance'} {self.code}"

    def net_volume(self) -> float:
        return round(self.minimum - float(self.retries), 2)

    def copy(self) -> CappedIdleClusterVariance:
        return CappedIdleClusterVariance(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            retries=self.retries,
            category=self.category,
            quantity=self.quantity,
            discount=self.discount,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_idle_cluster_variance(code: str, label: str) -> CappedIdleClusterVariance:
    """Starts a capped idle cluster variance in status created."""
    return CappedIdleClusterVariance(
        code=code,
        label=label,
        minimum=0.0,
        retries=0,
        category="",
        quantity=0,
        discount=0.0,
        pinned=False,
        status=CappedIdleClusterVarianceStatus.CREATED,
    )


class CappedIdleClusterVarianceRule(Protocol):
    """A rule a capped idle cluster variance must pass. Check returns its problems, or none."""

    def check(self, item: CappedIdleClusterVariance) -> list[str]: ...


@dataclass
class CappedIdleClusterVarianceRequiredLabelRule:
    message: str

    def check(self, item: CappedIdleClusterVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIdleClusterVarianceCodeLengthRule:
    max_length: int

    def check(self, item: CappedIdleClusterVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIdleClusterVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedIdleClusterVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class CappedIdleClusterVarianceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CappedIdleClusterVariance) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class CappedIdleClusterVarianceRequiredCodeRule:
    message: str

    def check(self, item: CappedIdleClusterVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIdleClusterVarianceValidator:
    """Runs every rule of a capped idle cluster variance."""

    rules: list[CappedIdleClusterVarianceRule]

    def validate(self, item: CappedIdleClusterVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedIdleClusterVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIdleClusterVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_idle_cluster_variance_validator() -> CappedIdleClusterVarianceValidator:
    return CappedIdleClusterVarianceValidator(
        rules=[CappedIdleClusterVarianceRequiredLabelRule(message="capped idle cluster variance needs an entry"), CappedIdleClusterVarianceCodeLengthRule(max_length=1000), CappedIdleClusterVarianceAllowedCodeRule(allowed=["batched"]), CappedIdleClusterVarianceMinimumRangeRule(min=3.1, max=2085.7), CappedIdleClusterVarianceRequiredCodeRule(message="capped idle cluster variance needs an entry")],
    )


class CappedIdleClusterVarianceFactor(Protocol):
    """One step of the capped idle cluster variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedIdleClusterVariance, value: float) -> float: ...


@dataclass
class FlaggedCappedIdleClusterVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedIdleClusterVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedIdleClusterVarianceRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: CappedIdleClusterVariance, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PercentCappedIdleClusterVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedIdleClusterVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedIdleClusterVarianceEngine:
    """Runs the capped idle cluster variance steps in order and keeps a trace of each."""

    steps: list[CappedIdleClusterVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedIdleClusterVariance) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[CappedIdleClusterVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_idle_cluster_variance_engine(flags: Registry) -> CappedIdleClusterVarianceEngine:
    return CappedIdleClusterVarianceEngine(
        steps=[FlaggedCappedIdleClusterVarianceAdjuster(flags=flags, flag="capped-idle-cluster-variance-legacy", percent=-4.5), CappedIdleClusterVarianceRetriesOffsetAdjuster(weight=0.07), PercentCappedIdleClusterVarianceAdjuster(percent=11.0)],
        trace=[],
        floor=3.7,
        ceiling=83912.5,
    )


def capped_idle_cluster_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def capped_idle_cluster_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10379.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10379.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_idle_cluster_variance_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_chargeback_profiles_for_variance(items: list[ChargebackProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_capped_idle_cluster_variances_from_profile(
    items: list[ChargebackProfile],
) -> list[CappedIdleClusterVariance]:
    out: list[CappedIdleClusterVariance] = []
    for item in items:
        derived = new_capped_idle_cluster_variance(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_capped_idle_cluster_variance(item: CappedIdleClusterVariance) -> str:
    return normalize_tiered_chargeback_estimate_code(item.code)
