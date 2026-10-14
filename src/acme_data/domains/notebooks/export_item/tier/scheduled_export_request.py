"""Scheduled export requests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledExportRequestStatus(StrEnum):
    """Where a scheduled export request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledExportRequest:
    """A scheduled export request. Its code is unique within a tenant."""

    code: str
    label: str
    attempts: int
    maximum: float
    external_ref: str
    status: ScheduledExportRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExportRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExportRequestStatus) -> bool:
        match self.status:
            case ScheduledExportRequestStatus.REQUESTED:
                match next_:
                    case ScheduledExportRequestStatus.REVOKED | ScheduledExportRequestStatus.EXPIRED:
                        return True
                return False
            case ScheduledExportRequestStatus.GRANTED:
                return next_ == ScheduledExportRequestStatus.REVOKED or next_ == ScheduledExportRequestStatus.EXPIRED
            case ScheduledExportRequestStatus.REVOKED:
                match next_:
                    case ScheduledExportRequestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledExportRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled export request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(float(self.attempts) * self.maximum, 2)

    def copy(self) -> ScheduledExportRequest:
        return ScheduledExportRequest(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            maximum=self.maximum,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_export_request(code: str, label: str) -> ScheduledExportRequest:
    """Starts a scheduled export request in status requested."""
    return ScheduledExportRequest(
        code=code,
        label=label,
        attempts=0,
        maximum=0.0,
        external_ref="",
        status=ScheduledExportRequestStatus.REQUESTED,
    )


class ScheduledExportRequestRule(Protocol):
    """A rule a scheduled export request must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExportRequest) -> list[str]: ...


@dataclass
class ScheduledExportRequestRequiredExternalRefRule:
    message: str

    def check(self, item: ScheduledExportRequest) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExportRequestRequiredLabelRule:
    message: str

    def check(self, item: ScheduledExportRequest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExportRequestCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledExportRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledExportRequestAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledExportRequest) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledExportRequestRequiredCodeRule:
    message: str

    def check(self, item: ScheduledExportRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExportRequestCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledExportRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExportRequestValidator:
    """Runs every rule of a scheduled export request."""

    rules: list[ScheduledExportRequestRule]

    def validate(self, item: ScheduledExportRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledExportRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExportRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_export_request_validator() -> ScheduledExportRequestValidator:
    return ScheduledExportRequestValidator(
        rules=[ScheduledExportRequestRequiredExternalRefRule(message="scheduled export request needs a value"), ScheduledExportRequestRequiredLabelRule(message="scheduled export request needs this field"), ScheduledExportRequestCodePrefixRule(prefix="ACM"), ScheduledExportRequestAttemptsRangeRule(min=64, max=3600), ScheduledExportRequestRequiredCodeRule(message="scheduled export request needs this field"), ScheduledExportRequestCodeLengthRule(max_length=255)],
    )


class ScheduledExportRequestFactor(Protocol):
    """One step of the scheduled export request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExportRequest, value: float) -> float: ...


@dataclass
class CapScheduledExportRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledExportRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledExportRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledExportRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledExportRequestMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: ScheduledExportRequest, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class FlaggedScheduledExportRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledExportRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledExportRequestEngine:
    """Runs the scheduled export request steps in order and keeps a trace of each."""

    steps: list[ScheduledExportRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledExportRequest) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledExportRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_export_request_engine(flags: Registry) -> ScheduledExportRequestEngine:
    return ScheduledExportRequestEngine(
        steps=[CapScheduledExportRequestAdjuster(cap=12854.0), MinimumScheduledExportRequestAdjuster(minimum=21.3), ScheduledExportRequestMaximumOffsetAdjuster(weight=0.47), FlaggedScheduledExportRequestAdjuster(flags=flags, flag="scheduled-export-request-lenient", percent=6.9)],
        trace=[],
        floor=3.6,
        ceiling=97409.0,
    )


@dataclass
class ScheduledExportRequestView:
    """How screens and exports show a scheduled export request."""

    code: str
    label: str
    attempts: str
    maximum: str
    external_ref: str
    status_label: str


def to_scheduled_export_request_view(item: ScheduledExportRequest) -> ScheduledExportRequestView:
    return ScheduledExportRequestView(
        code=truncate(item.code, 120),
        label=item.label,
        attempts=str(item.attempts),
        maximum=format(item.maximum, ".2f"),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_export_request_views(items: list[ScheduledExportRequest]) -> list[ScheduledExportRequestView]:
    views: list[ScheduledExportRequestView] = []
    for item in items:
        views.append(to_scheduled_export_request_view(item))
    return views


def sum_scheduled_export_request_view(view: ScheduledExportRequestView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_maximum = float(view.maximum)
    return float(parsed_attempts) + parsed_maximum


@dataclass
class ScheduledExportRequestReport:
    """Totals of scheduled export requests by label."""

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


def build_scheduled_export_request_report(
    title: str,
    items: list[ScheduledExportRequest],
    clock: Clock,
) -> ScheduledExportRequestReport:
    groups: dict[str, list[ScheduledExportRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledExportRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ScheduledExportRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_export_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_export_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40188.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40188.0:
            break
        spent += amount
        accepted += 1
    return accepted
