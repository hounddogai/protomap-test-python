"""Budget plans: the record, its validation rules, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.cost_notice.lenient_query_cost_notice import LenientQueryCostNotice
from acme_data.domains.costops.query_cost.cost_notice.query_cost_draft import classify_query_cost_draft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BudgetPlanStatus(StrEnum):
    """Where a budget plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BudgetPlan:
    """The record of a budget plan and its current status."""

    code: str
    title: str
    margin: float
    phone: str
    floor_value: float
    attributes: dict[str, str]
    notes: str
    window_days: int
    retries: int
    segment: str
    schema_version: int
    status: BudgetPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BudgetPlanStatus) -> bool:
        match self.status:
            case BudgetPlanStatus.NEW:
                return next_ == BudgetPlanStatus.DONE
            case BudgetPlanStatus.QUEUED:
                match next_:
                    case BudgetPlanStatus.RUNNING:
                        return True
                return False
            case BudgetPlanStatus.RUNNING:
                return next_ == BudgetPlanStatus.DONE or next_ == BudgetPlanStatus.FAILED
            case BudgetPlanStatus.DONE:
                match next_:
                    case BudgetPlanStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(self.floor_value - float(self.retries), 2)

    def copy(self) -> BudgetPlan:
        return BudgetPlan(
            code=self.code,
            title=self.title,
            margin=self.margin,
            phone=self.phone,
            floor_value=self.floor_value,
            attributes=self.attributes,
            notes=self.notes,
            window_days=self.window_days,
            retries=self.retries,
            segment=self.segment,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_budget_plan(code: str, title: str) -> BudgetPlan:
    """Starts a budget plan in status new."""
    return BudgetPlan(
        code=code,
        title=title,
        margin=0.0,
        phone="",
        floor_value=0.0,
        attributes={},
        notes="",
        window_days=0,
        retries=0,
        segment="",
        schema_version=0,
        status=BudgetPlanStatus.NEW,
    )


class BudgetPlanRule(Protocol):
    """A rule a budget plan must pass. Check returns its problems, or none."""

    def check(self, item: BudgetPlan) -> list[str]: ...


@dataclass
class BudgetPlanFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: BudgetPlan) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class BudgetPlanRetriesRangeRule:
    min: int
    max: int

    def check(self, item: BudgetPlan) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class BudgetPlanRequiredPhoneRule:
    message: str

    def check(self, item: BudgetPlan) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetPlanPhoneLengthRule:
    max_length: int

    def check(self, item: BudgetPlan) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetPlanCodePrefixRule:
    prefix: str

    def check(self, item: BudgetPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetPlanValidator:
    """Runs every rule of a budget plan."""

    rules: list[BudgetPlanRule]

    def validate(self, item: BudgetPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_plan_validator() -> BudgetPlanValidator:
    return BudgetPlanValidator(
        rules=[BudgetPlanFloorValueRangeRule(min=2.1, max=256.9), BudgetPlanRetriesRangeRule(min=32, max=86400), BudgetPlanRequiredPhoneRule(message="budget plan needs an entry"), BudgetPlanPhoneLengthRule(max_length=80), BudgetPlanCodePrefixRule(prefix="REF")],
    )


@dataclass
class BudgetPlanReport:
    """Totals of budget plans by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_budget_plan_report(title: str, items: list[BudgetPlan], clock: Clock) -> BudgetPlanReport:
    groups: dict[str, list[BudgetPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BudgetPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return BudgetPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_budget_plan_code(code: str) -> str:
    """Puts a budget plan code in its canonical BP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BP-"):
        return clean
    return f"BP-{clean.replace(' ', '-')}"


def budget_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_budget_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_budget_plan(score: float) -> str:
    """Names the band a budget plan score falls in."""
    if score < 37.8:
        return "critical"
    if score < 50.4:
        return "high"
    if score < 52.8:
        return "low"
    if score < 99.0:
        return "minimal"
    return "watch"


def summarize_lenient_query_cost_notices_for_plan(items: list[LenientQueryCostNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_budget_plans_from_notice(items: list[LenientQueryCostNotice]) -> list[BudgetPlan]:
    out: list[BudgetPlan] = []
    for item in items:
        derived = new_budget_plan(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_budget_plan(item: BudgetPlan) -> str:
    return classify_query_cost_draft(item.weighted_volume())
