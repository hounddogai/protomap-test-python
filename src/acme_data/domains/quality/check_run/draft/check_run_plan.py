"""Check run plans: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.ledger.expectation_entry import expectation_entry_weight
from acme_data.domains.quality.expectation.ledger.expectation_tier import ExpectationTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CheckRunPlanStatus(StrEnum):
    """Where a check run plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CheckRunPlan:
    """A check run plan as the check run team keeps it."""

    code: str
    title: str
    country: str
    floor_value: float
    owner_id: str
    minimum: float
    status: CheckRunPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CheckRunPlanStatus) -> bool:
        match self.status:
            case CheckRunPlanStatus.PROPOSED:
                return next_ == CheckRunPlanStatus.APPROVED or next_ == CheckRunPlanStatus.WITHDRAWN
            case CheckRunPlanStatus.APPROVED:
                return next_ == CheckRunPlanStatus.REJECTED or next_ == CheckRunPlanStatus.WITHDRAWN
            case CheckRunPlanStatus.REJECTED:
                return next_ == CheckRunPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: CheckRunPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_total(self) -> float:
        return round(self.floor_value - self.minimum, 2)

    def copy(self) -> CheckRunPlan:
        return CheckRunPlan(
            code=self.code,
            title=self.title,
            country=self.country,
            floor_value=self.floor_value,
            owner_id=self.owner_id,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_check_run_plan(code: str, title: str) -> CheckRunPlan:
    """Starts a check run plan in status proposed."""
    return CheckRunPlan(
        code=code,
        title=title,
        country="",
        floor_value=0.0,
        owner_id="",
        minimum=0.0,
        status=CheckRunPlanStatus.PROPOSED,
    )


class CheckRunPlanRule(Protocol):
    """A rule a check run plan must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunPlan) -> list[str]: ...


@dataclass
class CheckRunPlanCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunPlanCountryLengthRule:
    max_length: int

    def check(self, item: CheckRunPlan) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunPlanMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunPlan) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class CheckRunPlanRequiredOwnerIdRule:
    message: str

    def check(self, item: CheckRunPlan) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunPlanCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunPlanRequiredTitleRule:
    message: str

    def check(self, item: CheckRunPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunPlanValidator:
    """Runs every rule of a check run plan."""

    rules: list[CheckRunPlanRule]

    def validate(self, item: CheckRunPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_plan_validator() -> CheckRunPlanValidator:
    return CheckRunPlanValidator(
        rules=[CheckRunPlanCodeLengthRule(max_length=86400), CheckRunPlanCountryLengthRule(max_length=80), CheckRunPlanMinimumRangeRule(min=6.1, max=2979.0), CheckRunPlanRequiredOwnerIdRule(message="check run plan needs an entry"), CheckRunPlanCodePrefixRule(prefix="X"), CheckRunPlanRequiredTitleRule(message="check run plan needs this field")],
    )


class CheckRunPlanFactor(Protocol):
    """One step of the check run plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunPlan, value: float) -> float: ...


@dataclass
class MinimumCheckRunPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CheckRunPlanMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: CheckRunPlan, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredCheckRunPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CheckRunPlanEngine:
    """Runs the check run plan steps in order and keeps a trace of each."""

    steps: list[CheckRunPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CheckRunPlan) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_check_run_plan_engine() -> CheckRunPlanEngine:
    return CheckRunPlanEngine(
        steps=[MinimumCheckRunPlanAdjuster(minimum=19.8), CheckRunPlanMinimumOffsetAdjuster(weight=1.55), TieredCheckRunPlanAdjuster(bounds=[1526.0, 2248.0, 9661.0], rates=[0.99, 1.06, 1.0])],
        trace=[],
        floor=3.5,
        ceiling=67591.4,
    )


@dataclass
class CheckRunPlanReport:
    """Totals of check run plans by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_check_run_plan_report(title: str, items: list[CheckRunPlan], clock: Clock) -> CheckRunPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def check_run_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def check_run_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12100.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12100.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_check_run_plan_code(code: str) -> str:
    """Puts a check run plan code in its canonical CRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRP-"):
        return clean
    return f"CRP-{clean.replace(' ', '-')}"


def merge_check_run_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_expectation_tiers_for_plan(items: list[ExpectationTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_check_run_plans_from_tier(items: list[ExpectationTier]) -> list[CheckRunPlan]:
    out: list[CheckRunPlan] = []
    for item in items:
        derived = new_check_run_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_check_run_plan(item: CheckRunPlan) -> float:
    return expectation_entry_weight(2, True)
