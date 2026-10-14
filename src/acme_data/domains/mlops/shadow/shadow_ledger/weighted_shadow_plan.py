"""Weighted shadow plans: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedShadowPlanStatus(StrEnum):
    """Where a weighted shadow plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedShadowPlan:
    """A weighted shadow plan as the shadow team keeps it."""

    code: str
    title: str
    owner_team: str
    phone: str
    feature_name: str
    pinned: bool
    freshness_hours: int
    status: WeightedShadowPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedShadowPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedShadowPlanStatus) -> bool:
        match self.status:
            case WeightedShadowPlanStatus.CREATED:
                match next_:
                    case WeightedShadowPlanStatus.VALIDATED | WeightedShadowPlanStatus.RETIRED:
                        return True
                return False
            case WeightedShadowPlanStatus.VALIDATED:
                match next_:
                    case WeightedShadowPlanStatus.PUBLISHED | WeightedShadowPlanStatus.RETIRED:
                        return True
                return False
            case WeightedShadowPlanStatus.PUBLISHED:
                match next_:
                    case WeightedShadowPlanStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedShadowPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted shadow plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> WeightedShadowPlan:
        return WeightedShadowPlan(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            phone=self.phone,
            feature_name=self.feature_name,
            pinned=self.pinned,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_shadow_plan(code: str, title: str) -> WeightedShadowPlan:
    """Starts a weighted shadow plan in status created."""
    return WeightedShadowPlan(
        code=code,
        title=title,
        owner_team="",
        phone="",
        feature_name="",
        pinned=False,
        freshness_hours=0,
        status=WeightedShadowPlanStatus.CREATED,
    )


class WeightedShadowPlanRule(Protocol):
    """A rule a weighted shadow plan must pass. Check returns its problems, or none."""

    def check(self, item: WeightedShadowPlan) -> list[str]: ...


@dataclass
class WeightedShadowPlanPhoneLengthRule:
    max_length: int

    def check(self, item: WeightedShadowPlan) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedShadowPlanTitleLengthRule:
    max_length: int

    def check(self, item: WeightedShadowPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedShadowPlanOwnerTeamLengthRule:
    max_length: int

    def check(self, item: WeightedShadowPlan) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedShadowPlanRequiredTitleRule:
    message: str

    def check(self, item: WeightedShadowPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedShadowPlanRequiredPhoneRule:
    message: str

    def check(self, item: WeightedShadowPlan) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedShadowPlanValidator:
    """Runs every rule of a weighted shadow plan."""

    rules: list[WeightedShadowPlanRule]

    def validate(self, item: WeightedShadowPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedShadowPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedShadowPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_shadow_plan_validator() -> WeightedShadowPlanValidator:
    return WeightedShadowPlanValidator(
        rules=[WeightedShadowPlanPhoneLengthRule(max_length=120), WeightedShadowPlanTitleLengthRule(max_length=86400), WeightedShadowPlanOwnerTeamLengthRule(max_length=32), WeightedShadowPlanRequiredTitleRule(message="weighted shadow plan needs this field"), WeightedShadowPlanRequiredPhoneRule(message="weighted shadow plan needs a value")],
    )


class WeightedShadowPlanFactor(Protocol):
    """One step of the weighted shadow plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedShadowPlan, value: float) -> float: ...


@dataclass
class RoundingWeightedShadowPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedShadowPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamWeightedShadowPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: WeightedShadowPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedShadowPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedShadowPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWeightedShadowPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedShadowPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedShadowPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedShadowPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedShadowPlanEngine:
    """Runs the weighted shadow plan steps in order and keeps a trace of each."""

    steps: list[WeightedShadowPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedShadowPlan) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[WeightedShadowPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_shadow_plan_engine(flags: Registry) -> WeightedShadowPlanEngine:
    return WeightedShadowPlanEngine(
        steps=[RoundingWeightedShadowPlanAdjuster(step=1.0), OwnerTeamWeightedShadowPlanAdjuster(factors={"north": 0.72}), CapWeightedShadowPlanAdjuster(cap=33339.0), FlaggedWeightedShadowPlanAdjuster(flags=flags, flag="weighted-shadow-plan-strict", percent=-7.3), TieredWeightedShadowPlanAdjuster(bounds=[6141.0, 6729.0], rates=[0.83, 1.02])],
        trace=[],
        floor=3.0,
        ceiling=20367.0,
    )


@dataclass
class WeightedShadowPlanView:
    """How screens and exports show a weighted shadow plan."""

    code_text: str
    title_text: str
    owner_team: str
    phone: str
    feature_name: str
    pinned: str
    freshness_hours: str
    status_label: str


def to_weighted_shadow_plan_view(item: WeightedShadowPlan) -> WeightedShadowPlanView:
    return WeightedShadowPlanView(
        code_text=item.code,
        title_text=item.title,
        owner_team=item.owner_team,
        phone=item.phone,
        feature_name=item.feature_name,
        pinned=f"{item.pinned}",
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_shadow_plan_views(items: list[WeightedShadowPlan]) -> list[WeightedShadowPlanView]:
    views: list[WeightedShadowPlanView] = []
    for item in items:
        views.append(to_weighted_shadow_plan_view(item))
    return views


def sum_weighted_shadow_plan_view(view: WeightedShadowPlanView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_freshness_hours)


@dataclass
class WeightedShadowPlanReport:
    """Totals of weighted shadow plans by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_weighted_shadow_plan_report(
    title: str,
    items: list[WeightedShadowPlan],
    clock: Clock,
) -> WeightedShadowPlanReport:
    groups: dict[str, list[WeightedShadowPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedShadowPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return WeightedShadowPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_shadow_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-shadow-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_shadow_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83412.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83412.0:
            break
        spent += amount
        accepted += 1
    return accepted
