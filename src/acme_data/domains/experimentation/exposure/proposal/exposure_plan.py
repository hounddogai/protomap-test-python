"""Exposure plans: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposurePlanStatus(StrEnum):
    """Where a exposure plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposurePlan:
    """A exposure plan. Its code is unique within a tenant."""

    code: str
    label: str
    description: str
    unit: str
    job_id: str
    sample_rate: float
    phone: str
    channel: str
    duration_minutes: int
    status: ExposurePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposurePlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposurePlanStatus) -> bool:
        match self.status:
            case ExposurePlanStatus.NEW:
                return next_ == ExposurePlanStatus.DONE or next_ == ExposurePlanStatus.FAILED
            case ExposurePlanStatus.QUEUED:
                match next_:
                    case ExposurePlanStatus.DONE:
                        return True
                return False
            case ExposurePlanStatus.RUNNING:
                return next_ == ExposurePlanStatus.FAILED
            case ExposurePlanStatus.DONE:
                return next_ == ExposurePlanStatus.FAILED
        return False

    def move_to(self, next_: ExposurePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(self.sample_rate - float(self.duration_minutes), 2)

    def copy(self) -> ExposurePlan:
        return ExposurePlan(
            code=self.code,
            label=self.label,
            description=self.description,
            unit=self.unit,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            phone=self.phone,
            channel=self.channel,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_exposure_plan(code: str, label: str) -> ExposurePlan:
    """Starts a exposure plan in status new."""
    return ExposurePlan(
        code=code,
        label=label,
        description="",
        unit="",
        job_id="",
        sample_rate=0.0,
        phone="",
        channel="",
        duration_minutes=0,
        status=ExposurePlanStatus.NEW,
    )


class ExposurePlanRule(Protocol):
    """A rule a exposure plan must pass. Check returns its problems, or none."""

    def check(self, item: ExposurePlan) -> list[str]: ...


@dataclass
class ExposurePlanRequiredLabelRule:
    message: str

    def check(self, item: ExposurePlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposurePlanDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ExposurePlan) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposurePlanUnitLengthRule:
    max_length: int

    def check(self, item: ExposurePlan) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposurePlanCodeLengthRule:
    max_length: int

    def check(self, item: ExposurePlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposurePlanValidator:
    """Runs every rule of a exposure plan."""

    rules: list[ExposurePlanRule]

    def validate(self, item: ExposurePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposurePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposurePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_plan_validator() -> ExposurePlanValidator:
    return ExposurePlanValidator(
        rules=[ExposurePlanRequiredLabelRule(message="exposure plan needs this field"), ExposurePlanDurationMinutesRangeRule(min=16, max=16), ExposurePlanUnitLengthRule(max_length=120), ExposurePlanCodeLengthRule(max_length=80)],
    )


class ExposurePlanFactor(Protocol):
    """One step of the exposure plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposurePlan, value: float) -> float: ...


@dataclass
class CapExposurePlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposurePlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExposurePlanSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ExposurePlan, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TieredExposurePlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposurePlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExposurePlanEngine:
    """Runs the exposure plan steps in order and keeps a trace of each."""

    steps: list[ExposurePlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExposurePlan) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ExposurePlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_exposure_plan_engine() -> ExposurePlanEngine:
    return ExposurePlanEngine(
        steps=[CapExposurePlanAdjuster(cap=7241.0), ExposurePlanSampleRateOffsetAdjuster(weight=1.5), TieredExposurePlanAdjuster(bounds=[484.0, 659.0], rates=[0.93, 0.99])],
        trace=[],
        floor=2.1,
        ceiling=11010.8,
    )


@dataclass
class ExposurePlanReport:
    """Totals of exposure plans by unit."""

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


def build_exposure_plan_report(title: str, items: list[ExposurePlan], clock: Clock) -> ExposurePlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ExposurePlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_exposure_plan_code(code: str) -> str:
    """Puts a exposure plan code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"


def exposure_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def exposure_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70795.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70795.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_exposure_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
