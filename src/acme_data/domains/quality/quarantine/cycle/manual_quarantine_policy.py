"""Manual quarantine policies: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.reservation.capped_check_run_plan import capped_check_run_plan_bucket
from acme_data.domains.quality.check_run.reservation.check_run_quota import CheckRunQuota
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ManualQuarantinePolicyStatus(StrEnum):
    """Where a manual quarantine policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualQuarantinePolicy:
    """A manual quarantine policy. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    row_count: int
    region: str
    freshness_hours: int
    summary: str
    discount: float
    amount: float
    status: ManualQuarantinePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQuarantinePolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualQuarantinePolicyStatus) -> bool:
        match self.status:
            case ManualQuarantinePolicyStatus.OPEN:
                return next_ == ManualQuarantinePolicyStatus.REOPENED
            case ManualQuarantinePolicyStatus.IN_REVIEW:
                return next_ == ManualQuarantinePolicyStatus.REOPENED or next_ == ManualQuarantinePolicyStatus.ARCHIVED
            case ManualQuarantinePolicyStatus.RESOLVED:
                return next_ == ManualQuarantinePolicyStatus.REOPENED or next_ == ManualQuarantinePolicyStatus.ARCHIVED
            case ManualQuarantinePolicyStatus.REOPENED:
                match next_:
                    case ManualQuarantinePolicyStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualQuarantinePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual quarantine policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual quarantine policy'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.row_count) + self.amount, 2)

    def copy(self) -> ManualQuarantinePolicy:
        return ManualQuarantinePolicy(
            code=self.code,
            title=self.title,
            rate=self.rate,
            row_count=self.row_count,
            region=self.region,
            freshness_hours=self.freshness_hours,
            summary=self.summary,
            discount=self.discount,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_quarantine_policy(code: str, title: str) -> ManualQuarantinePolicy:
    """Starts a manual quarantine policy in status open."""
    return ManualQuarantinePolicy(
        code=code,
        title=title,
        rate=0.0,
        row_count=0,
        region="",
        freshness_hours=0,
        summary="",
        discount=0.0,
        amount=0.0,
        status=ManualQuarantinePolicyStatus.OPEN,
    )


class ManualQuarantinePolicyRule(Protocol):
    """A rule a manual quarantine policy must pass. Check returns its problems, or none."""

    def check(self, item: ManualQuarantinePolicy) -> list[str]: ...


@dataclass
class ManualQuarantinePolicyRequiredTitleRule:
    message: str

    def check(self, item: ManualQuarantinePolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQuarantinePolicyRequiredSummaryRule:
    message: str

    def check(self, item: ManualQuarantinePolicy) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQuarantinePolicyDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ManualQuarantinePolicy) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ManualQuarantinePolicyRequiredCodeRule:
    message: str

    def check(self, item: ManualQuarantinePolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQuarantinePolicyValidator:
    """Runs every rule of a manual quarantine policy."""

    rules: list[ManualQuarantinePolicyRule]

    def validate(self, item: ManualQuarantinePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualQuarantinePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQuarantinePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_quarantine_policy_validator() -> ManualQuarantinePolicyValidator:
    return ManualQuarantinePolicyValidator(
        rules=[ManualQuarantinePolicyRequiredTitleRule(message="manual quarantine policy needs a value"), ManualQuarantinePolicyRequiredSummaryRule(message="manual quarantine policy needs this field"), ManualQuarantinePolicyDiscountRangeRule(min=6.8, max=4881.0), ManualQuarantinePolicyRequiredCodeRule(message="manual quarantine policy needs this field")],
    )


class ManualQuarantinePolicyAdjuster(Protocol):
    """One step of the manual quarantine policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualQuarantinePolicy, value: float) -> float: ...


@dataclass
class TieredManualQuarantinePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualQuarantinePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualQuarantinePolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualQuarantinePolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualQuarantinePolicyDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: ManualQuarantinePolicy, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class CapManualQuarantinePolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualQuarantinePolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingManualQuarantinePolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualQuarantinePolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualQuarantinePolicyEngine:
    """Runs the manual quarantine policy steps in order and keeps a trace of each."""

    steps: list[ManualQuarantinePolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualQuarantinePolicy) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualQuarantinePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_quarantine_policy_engine() -> ManualQuarantinePolicyEngine:
    return ManualQuarantinePolicyEngine(
        steps=[TieredManualQuarantinePolicyAdjuster(bounds=[891.0, 1007.0, 2137.0, 7173.0], rates=[0.88, 1.19, 0.83, 1.17]), MinimumManualQuarantinePolicyAdjuster(minimum=49.4), ManualQuarantinePolicyDiscountOffsetAdjuster(weight=1.41), CapManualQuarantinePolicyAdjuster(cap=43819.0), RoundingManualQuarantinePolicyAdjuster(step=0.25)],
        trace=[],
        floor=2.5,
        ceiling=30623.0,
    )


@dataclass
class ManualQuarantinePolicyView:
    """How screens and exports show a manual quarantine policy."""

    code: str
    title: str
    rate: str
    row_count: str
    region_text: str
    freshness_hours: str
    summary: str
    discount: str
    amount: str
    status_label: str


def to_manual_quarantine_policy_view(item: ManualQuarantinePolicy) -> ManualQuarantinePolicyView:
    return ManualQuarantinePolicyView(
        code=truncate(item.code, 80),
        title=item.title,
        rate=format(item.rate, ".2f"),
        row_count=str(item.row_count),
        region_text=truncate(item.region, 80),
        freshness_hours=str(item.freshness_hours),
        summary=item.summary,
        discount=format(item.discount, ".2f"),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_quarantine_policy_views(items: list[ManualQuarantinePolicy]) -> list[ManualQuarantinePolicyView]:
    views: list[ManualQuarantinePolicyView] = []
    for item in items:
        views.append(to_manual_quarantine_policy_view(item))
    return views


def sum_manual_quarantine_policy_view(view: ManualQuarantinePolicyView) -> float:
    parsed_rate = float(view.rate)
    parsed_row_count = int(view.row_count)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_rate + float(parsed_row_count) + float(parsed_freshness_hours)


def manual_quarantine_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93269.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93269.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_quarantine_policy_code(code: str) -> str:
    """Puts a manual quarantine policy code in its canonical MQP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MQP-"):
        return clean
    return f"MQP-{clean.replace(' ', '-')}"


def summarize_check_run_quotas_for_policy(items: list[CheckRunQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_manual_quarantine_policies_from_quota(items: list[CheckRunQuota]) -> list[ManualQuarantinePolicy]:
    out: list[ManualQuarantinePolicy] = []
    for item in items:
        derived = new_manual_quarantine_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_manual_quarantine_policy(item: ManualQuarantinePolicy) -> str:
    return capped_check_run_plan_bucket(item.net_load())
