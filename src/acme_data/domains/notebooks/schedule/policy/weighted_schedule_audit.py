"""Weighted schedule audits: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class WeightedScheduleAuditStatus(StrEnum):
    """Where a weighted schedule audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedScheduleAudit:
    """A weighted schedule audit. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    title: str
    threshold: float
    unit: str
    status: WeightedScheduleAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedScheduleAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedScheduleAuditStatus) -> bool:
        match self.status:
            case WeightedScheduleAuditStatus.REQUESTED:
                match next_:
                    case WeightedScheduleAuditStatus.EXPIRED:
                        return True
                return False
            case WeightedScheduleAuditStatus.GRANTED:
                return next_ == WeightedScheduleAuditStatus.EXPIRED
            case WeightedScheduleAuditStatus.REVOKED:
                return next_ == WeightedScheduleAuditStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedScheduleAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted schedule audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted schedule audit'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.duration_minutes) * self.threshold, 2)

    def copy(self) -> WeightedScheduleAudit:
        return WeightedScheduleAudit(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            title=self.title,
            threshold=self.threshold,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_schedule_audit(code: str, label: str) -> WeightedScheduleAudit:
    """Starts a weighted schedule audit in status requested."""
    return WeightedScheduleAudit(
        code=code,
        label=label,
        duration_minutes=0,
        title="",
        threshold=0.0,
        unit="",
        status=WeightedScheduleAuditStatus.REQUESTED,
    )


class WeightedScheduleAuditRule(Protocol):
    """A rule a weighted schedule audit must pass. Check returns its problems, or none."""

    def check(self, item: WeightedScheduleAudit) -> list[str]: ...


@dataclass
class WeightedScheduleAuditCodeLengthRule:
    max_length: int

    def check(self, item: WeightedScheduleAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedScheduleAuditCodePrefixRule:
    prefix: str

    def check(self, item: WeightedScheduleAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedScheduleAuditRequiredCodeRule:
    message: str

    def check(self, item: WeightedScheduleAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedScheduleAuditTitleLengthRule:
    max_length: int

    def check(self, item: WeightedScheduleAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedScheduleAuditRequiredLabelRule:
    message: str

    def check(self, item: WeightedScheduleAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedScheduleAuditAllowedLabelRule:
    allowed: list[str]

    def check(self, item: WeightedScheduleAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class WeightedScheduleAuditValidator:
    """Runs every rule of a weighted schedule audit."""

    rules: list[WeightedScheduleAuditRule]

    def validate(self, item: WeightedScheduleAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedScheduleAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedScheduleAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_schedule_audit_validator() -> WeightedScheduleAuditValidator:
    return WeightedScheduleAuditValidator(
        rules=[WeightedScheduleAuditCodeLengthRule(max_length=3600), WeightedScheduleAuditCodePrefixRule(prefix="OPS"), WeightedScheduleAuditRequiredCodeRule(message="weighted schedule audit needs a value"), WeightedScheduleAuditTitleLengthRule(max_length=3600), WeightedScheduleAuditRequiredLabelRule(message="weighted schedule audit needs an entry"), WeightedScheduleAuditAllowedLabelRule(allowed=["primary"])],
    )


class WeightedScheduleAuditModifier(Protocol):
    """One step of the weighted schedule audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedScheduleAudit, value: float) -> float: ...


@dataclass
class CapWeightedScheduleAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedScheduleAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredWeightedScheduleAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedScheduleAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedScheduleAuditThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: WeightedScheduleAudit, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class FlaggedWeightedScheduleAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedScheduleAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedScheduleAuditEngine:
    """Runs the weighted schedule audit steps in order and keeps a trace of each."""

    steps: list[WeightedScheduleAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedScheduleAudit) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[WeightedScheduleAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_schedule_audit_engine(flags: Registry) -> WeightedScheduleAuditEngine:
    return WeightedScheduleAuditEngine(
        steps=[CapWeightedScheduleAuditAdjuster(cap=26492.0), TieredWeightedScheduleAuditAdjuster(bounds=[13.0, 7221.0], rates=[1.12, 1.0]), WeightedScheduleAuditThresholdOffsetAdjuster(weight=1.6), FlaggedWeightedScheduleAuditAdjuster(flags=flags, flag="weighted-schedule-audit-capped", percent=-6.5)],
        trace=[],
        floor=0.3,
        ceiling=25387.8,
    )


@dataclass
class WeightedScheduleAuditView:
    """How screens and exports show a weighted schedule audit."""

    code: str
    label: str
    duration_minutes: str
    title: str
    threshold_text: str
    unit: str
    status_label: str


def to_weighted_schedule_audit_view(item: WeightedScheduleAudit) -> WeightedScheduleAuditView:
    return WeightedScheduleAuditView(
        code=item.code,
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        title=item.title,
        threshold_text=format(item.threshold, ".2f"),
        unit=truncate(item.unit, 80),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_schedule_audit_views(items: list[WeightedScheduleAudit]) -> list[WeightedScheduleAuditView]:
    views: list[WeightedScheduleAuditView] = []
    for item in items:
        views.append(to_weighted_schedule_audit_view(item))
    return views


def sum_weighted_schedule_audit_view(view: WeightedScheduleAuditView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_duration_minutes) + parsed_threshold


def weighted_schedule_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def weighted_schedule_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63595.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63595.0:
            break
        spent += amount
        accepted += 1
    return accepted
