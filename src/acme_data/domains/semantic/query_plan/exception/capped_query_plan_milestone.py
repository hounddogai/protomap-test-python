"""Capped query plan milestones: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedQueryPlanMilestoneStatus(StrEnum):
    """Where a capped query plan milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedQueryPlanMilestone:
    """A capped query plan milestone. Its code is unique within a tenant."""

    code: str
    label: str
    budget: float
    priority: int
    job_id: str
    active: bool
    external_ref: str
    sample_rate: float
    phone: str
    null_ratio: float
    version: int
    status: CappedQueryPlanMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQueryPlanMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedQueryPlanMilestoneStatus) -> bool:
        match self.status:
            case CappedQueryPlanMilestoneStatus.NEW:
                return next_ == CappedQueryPlanMilestoneStatus.RUNNING
            case CappedQueryPlanMilestoneStatus.QUEUED:
                return next_ == CappedQueryPlanMilestoneStatus.RUNNING or next_ == CappedQueryPlanMilestoneStatus.DONE
            case CappedQueryPlanMilestoneStatus.RUNNING:
                return next_ == CappedQueryPlanMilestoneStatus.FAILED
            case CappedQueryPlanMilestoneStatus.DONE:
                match next_:
                    case CappedQueryPlanMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedQueryPlanMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped query plan milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'capped query plan milestone'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.version) + float(self.priority), 2)

    def copy(self) -> CappedQueryPlanMilestone:
        return CappedQueryPlanMilestone(
            code=self.code,
            label=self.label,
            budget=self.budget,
            priority=self.priority,
            job_id=self.job_id,
            active=self.active,
            external_ref=self.external_ref,
            sample_rate=self.sample_rate,
            phone=self.phone,
            null_ratio=self.null_ratio,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_query_plan_milestone(code: str, label: str) -> CappedQueryPlanMilestone:
    """Starts a capped query plan milestone in status new."""
    return CappedQueryPlanMilestone(
        code=code,
        label=label,
        budget=0.0,
        priority=0,
        job_id="",
        active=False,
        external_ref="",
        sample_rate=0.0,
        phone="",
        null_ratio=0.0,
        version=0,
        status=CappedQueryPlanMilestoneStatus.NEW,
    )


class CappedQueryPlanMilestoneRule(Protocol):
    """A rule a capped query plan milestone must pass. Check returns its problems, or none."""

    def check(self, item: CappedQueryPlanMilestone) -> list[str]: ...


@dataclass
class CappedQueryPlanMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: CappedQueryPlanMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQueryPlanMilestoneJobIdLengthRule:
    max_length: int

    def check(self, item: CappedQueryPlanMilestone) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQueryPlanMilestoneAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CappedQueryPlanMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class CappedQueryPlanMilestoneRequiredExternalRefRule:
    message: str

    def check(self, item: CappedQueryPlanMilestone) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryPlanMilestoneActiveGuardRule:
    limit: float

    def check(self, item: CappedQueryPlanMilestone) -> list[str]:
        if item.active and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while active"]
        return []


@dataclass
class CappedQueryPlanMilestoneRequiredJobIdRule:
    message: str

    def check(self, item: CappedQueryPlanMilestone) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryPlanMilestoneValidator:
    """Runs every rule of a capped query plan milestone."""

    rules: list[CappedQueryPlanMilestoneRule]

    def validate(self, item: CappedQueryPlanMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedQueryPlanMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQueryPlanMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_query_plan_milestone_validator() -> CappedQueryPlanMilestoneValidator:
    return CappedQueryPlanMilestoneValidator(
        rules=[CappedQueryPlanMilestoneLabelLengthRule(max_length=32), CappedQueryPlanMilestoneJobIdLengthRule(max_length=64), CappedQueryPlanMilestoneAllowedLabelRule(allowed=["regional", "pending"]), CappedQueryPlanMilestoneRequiredExternalRefRule(message="capped query plan milestone needs this field"), CappedQueryPlanMilestoneActiveGuardRule(limit=0.5), CappedQueryPlanMilestoneRequiredJobIdRule(message="capped query plan milestone needs this field")],
    )


class CappedQueryPlanMilestoneStep(Protocol):
    """One step of the capped query plan milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedQueryPlanMilestone, value: float) -> float: ...


@dataclass
class FlaggedCappedQueryPlanMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedQueryPlanMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCappedQueryPlanMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedQueryPlanMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedQueryPlanMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedQueryPlanMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelCappedQueryPlanMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedQueryPlanMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedQueryPlanMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedQueryPlanMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedQueryPlanMilestoneEngine:
    """Runs the capped query plan milestone steps in order and keeps a trace of each."""

    steps: list[CappedQueryPlanMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedQueryPlanMilestone) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[CappedQueryPlanMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_query_plan_milestone_engine(flags: Registry) -> CappedQueryPlanMilestoneEngine:
    return CappedQueryPlanMilestoneEngine(
        steps=[FlaggedCappedQueryPlanMilestoneAdjuster(flags=flags, flag="capped-query-plan-milestone-pending", percent=-6.6), PercentCappedQueryPlanMilestoneAdjuster(percent=23.2), MinimumCappedQueryPlanMilestoneAdjuster(minimum=28.5), LabelCappedQueryPlanMilestoneAdjuster(factors={"south": 1.01}), TieredCappedQueryPlanMilestoneAdjuster(bounds=[1359.0, 1795.0, 7861.0, 7943.0], rates=[1.0, 0.97, 0.8, 0.92])],
        trace=[],
        floor=3.3,
        ceiling=80408.2,
    )


@dataclass
class CappedQueryPlanMilestoneView:
    """How screens and exports show a capped query plan milestone."""

    code: str
    label: str
    budget: str
    priority_text: str
    job_id: str
    active: str
    external_ref: str
    sample_rate: str
    phone_text: str
    null_ratio: str
    version: str
    status_label: str


def to_capped_query_plan_milestone_view(item: CappedQueryPlanMilestone) -> CappedQueryPlanMilestoneView:
    return CappedQueryPlanMilestoneView(
        code=item.code,
        label=item.label,
        budget=format(item.budget, ".2f"),
        priority_text=str(item.priority),
        job_id=truncate(item.job_id, 40),
        active=f"{item.active}",
        external_ref=item.external_ref,
        sample_rate=format(item.sample_rate, ".2f"),
        phone_text=item.phone,
        null_ratio=format(item.null_ratio, ".2f"),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_capped_query_plan_milestone_views(
    items: list[CappedQueryPlanMilestone],
) -> list[CappedQueryPlanMilestoneView]:
    views: list[CappedQueryPlanMilestoneView] = []
    for item in items:
        views.append(to_capped_query_plan_milestone_view(item))
    return views


def sum_capped_query_plan_milestone_view(view: CappedQueryPlanMilestoneView) -> float:
    parsed_budget = float(view.budget)
    parsed_priority = int(view.priority_text)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_budget + float(parsed_priority) + parsed_sample_rate


@dataclass
class CappedQueryPlanMilestoneReport:
    """Totals of capped query plan milestones by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_capped_query_plan_milestone_report(
    title: str,
    items: list[CappedQueryPlanMilestone],
    clock: Clock,
) -> CappedQueryPlanMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedQueryPlanMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_query_plan_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_query_plan_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85969.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85969.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_query_plan_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
