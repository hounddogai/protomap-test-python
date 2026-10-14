"""Incident plans: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentPlanStatus(StrEnum):
    """Where a incident plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class IncidentPlan:
    """A incident plan. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    window_days: int
    dataset_id: str
    weight: float
    ends_at: int
    created_at: int
    unit: str
    status: IncidentPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentPlanStatus) -> bool:
        match self.status:
            case IncidentPlanStatus.REQUESTED:
                return next_ == IncidentPlanStatus.EXPIRED
            case IncidentPlanStatus.GRANTED:
                return next_ == IncidentPlanStatus.EXPIRED
            case IncidentPlanStatus.REVOKED:
                match next_:
                    case IncidentPlanStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'incident plan'} {self.code}"

    def net_volume(self) -> float:
        return round(self.weight - float(self.ends_at), 2)

    def copy(self) -> IncidentPlan:
        return IncidentPlan(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            weight=self.weight,
            ends_at=self.ends_at,
            created_at=self.created_at,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_incident_plan(code: str, name: str) -> IncidentPlan:
    """Starts a incident plan in status requested."""
    return IncidentPlan(
        code=code,
        name=name,
        schema_version=0,
        window_days=0,
        dataset_id="",
        weight=0.0,
        ends_at=0,
        created_at=0,
        unit="",
        status=IncidentPlanStatus.REQUESTED,
    )


class IncidentPlanRule(Protocol):
    """A rule a incident plan must pass. Check returns its problems, or none."""

    def check(self, item: IncidentPlan) -> list[str]: ...


@dataclass
class IncidentPlanWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: IncidentPlan) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentPlanDatasetIdLengthRule:
    max_length: int

    def check(self, item: IncidentPlan) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentPlanWeightRangeRule:
    min: float
    max: float

    def check(self, item: IncidentPlan) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class IncidentPlanValidator:
    """Runs every rule of a incident plan."""

    rules: list[IncidentPlanRule]

    def validate(self, item: IncidentPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_plan_validator() -> IncidentPlanValidator:
    return IncidentPlanValidator(
        rules=[IncidentPlanWindowDaysRangeRule(min=16, max=3600), IncidentPlanDatasetIdLengthRule(max_length=16), IncidentPlanWeightRangeRule(min=8.0, max=3239.3)],
    )


class IncidentPlanAdjuster(Protocol):
    """One step of the incident plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentPlan, value: float) -> float: ...


@dataclass
class PercentIncidentPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumIncidentPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapIncidentPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedIncidentPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitIncidentPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: IncidentPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IncidentPlanEngine:
    """Runs the incident plan steps in order and keeps a trace of each."""

    steps: list[IncidentPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentPlan) -> float:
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

    def evaluate_all(self, items: list[IncidentPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_plan_engine(flags: Registry) -> IncidentPlanEngine:
    return IncidentPlanEngine(
        steps=[PercentIncidentPlanAdjuster(percent=18.0), MinimumIncidentPlanAdjuster(minimum=46.5), CapIncidentPlanAdjuster(cap=8004.0), FlaggedIncidentPlanAdjuster(flags=flags, flag="incident-plan-batched", percent=-4.3), UnitIncidentPlanAdjuster(factors={"south": 1.31, "retail": 0.79})],
        trace=[],
        floor=0.5,
        ceiling=86328.6,
    )


@dataclass
class IncidentPlanView:
    """How screens and exports show a incident plan."""

    code: str
    name: str
    schema_version: str
    window_days: str
    dataset_id: str
    weight: str
    ends_at: str
    created_at: str
    unit: str
    status_label: str


def to_incident_plan_view(item: IncidentPlan) -> IncidentPlanView:
    return IncidentPlanView(
        code=item.code,
        name=item.name,
        schema_version=str(item.schema_version),
        window_days=str(item.window_days),
        dataset_id=item.dataset_id,
        weight=format(item.weight, ".2f"),
        ends_at=str(item.ends_at),
        created_at=str(item.created_at),
        unit=truncate(item.unit, 64),
        status_label=f"{item.status}".upper(),
    )


def to_incident_plan_views(items: list[IncidentPlan]) -> list[IncidentPlanView]:
    views: list[IncidentPlanView] = []
    for item in items:
        views.append(to_incident_plan_view(item))
    return views


def sum_incident_plan_view(view: IncidentPlanView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_window_days = int(view.window_days)
    parsed_weight = float(view.weight)
    return float(parsed_schema_version) + float(parsed_window_days) + parsed_weight


@dataclass
class IncidentPlanReport:
    """Totals of incident plans by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_incident_plan_report(title: str, items: list[IncidentPlan], clock: Clock) -> IncidentPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return IncidentPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_incident_plan_code(code: str) -> str:
    """Puts a incident plan code in its canonical IP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IP-"):
        return clean
    return f"IP-{clean.replace(' ', '-')}"


def classify_incident_plan(score: float) -> str:
    """Names the band a incident plan score falls in."""
    if score < 33.4:
        return "medium"
    if score < 41.3:
        return "elevated"
    if score < 70.0:
        return "critical"
    if score < 86.1:
        return "high"
    return "low"
