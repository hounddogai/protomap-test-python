"""Pending rollback requests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingRollbackRequestStatus(StrEnum):
    """Where a pending rollback request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingRollbackRequest:
    """A pending rollback request as the rollback team keeps it."""

    code: str
    name: str
    category: str
    timezone: str
    region: str
    score: float
    status: PendingRollbackRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingRollbackRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingRollbackRequestStatus) -> bool:
        match self.status:
            case PendingRollbackRequestStatus.PROPOSED:
                match next_:
                    case PendingRollbackRequestStatus.APPROVED | PendingRollbackRequestStatus.REJECTED:
                        return True
                return False
            case PendingRollbackRequestStatus.APPROVED:
                return next_ == PendingRollbackRequestStatus.REJECTED or next_ == PendingRollbackRequestStatus.WITHDRAWN
            case PendingRollbackRequestStatus.REJECTED:
                return next_ == PendingRollbackRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingRollbackRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending rollback request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PendingRollbackRequest:
        return PendingRollbackRequest(
            code=self.code,
            name=self.name,
            category=self.category,
            timezone=self.timezone,
            region=self.region,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_rollback_request(code: str, name: str) -> PendingRollbackRequest:
    """Starts a pending rollback request in status proposed."""
    return PendingRollbackRequest(
        code=code,
        name=name,
        category="",
        timezone="",
        region="",
        score=0.0,
        status=PendingRollbackRequestStatus.PROPOSED,
    )


class PendingRollbackRequestRule(Protocol):
    """A rule a pending rollback request must pass. Check returns its problems, or none."""

    def check(self, item: PendingRollbackRequest) -> list[str]: ...


@dataclass
class PendingRollbackRequestRequiredTimezoneRule:
    message: str

    def check(self, item: PendingRollbackRequest) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingRollbackRequestScoreRangeRule:
    min: float
    max: float

    def check(self, item: PendingRollbackRequest) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingRollbackRequestCodePrefixRule:
    prefix: str

    def check(self, item: PendingRollbackRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingRollbackRequestTimezoneLengthRule:
    max_length: int

    def check(self, item: PendingRollbackRequest) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRollbackRequestCodeLengthRule:
    max_length: int

    def check(self, item: PendingRollbackRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRollbackRequestValidator:
    """Runs every rule of a pending rollback request."""

    rules: list[PendingRollbackRequestRule]

    def validate(self, item: PendingRollbackRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingRollbackRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingRollbackRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_rollback_request_validator() -> PendingRollbackRequestValidator:
    return PendingRollbackRequestValidator(
        rules=[PendingRollbackRequestRequiredTimezoneRule(message="pending rollback request needs this field"), PendingRollbackRequestScoreRangeRule(min=3.2, max=3979.6), PendingRollbackRequestCodePrefixRule(prefix="REF"), PendingRollbackRequestTimezoneLengthRule(max_length=1000), PendingRollbackRequestCodeLengthRule(max_length=120)],
    )


class PendingRollbackRequestStep(Protocol):
    """One step of the pending rollback request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingRollbackRequest, value: float) -> float: ...


@dataclass
class RoundingPendingRollbackRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingRollbackRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingRollbackRequestScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PendingRollbackRequest, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class CapPendingRollbackRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingRollbackRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingRollbackRequestEngine:
    """Runs the pending rollback request steps in order and keeps a trace of each."""

    steps: list[PendingRollbackRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingRollbackRequest) -> float:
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

    def evaluate_all(self, items: list[PendingRollbackRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_rollback_request_engine() -> PendingRollbackRequestEngine:
    return PendingRollbackRequestEngine(
        steps=[RoundingPendingRollbackRequestAdjuster(step=1.0), PendingRollbackRequestScoreOffsetAdjuster(weight=1.06), CapPendingRollbackRequestAdjuster(cap=4551.0)],
        trace=[],
        floor=5.0,
        ceiling=81719.7,
    )


@dataclass
class PendingRollbackRequestView:
    """How screens and exports show a pending rollback request."""

    code: str
    name: str
    category_text: str
    timezone_text: str
    region: str
    score: str
    status_label: str


def to_pending_rollback_request_view(item: PendingRollbackRequest) -> PendingRollbackRequestView:
    return PendingRollbackRequestView(
        code=item.code,
        name=truncate(item.name, 80),
        category_text=item.category,
        timezone_text=item.timezone,
        region=truncate(item.region, 80),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_rollback_request_views(items: list[PendingRollbackRequest]) -> list[PendingRollbackRequestView]:
    views: list[PendingRollbackRequestView] = []
    for item in items:
        views.append(to_pending_rollback_request_view(item))
    return views


def sum_pending_rollback_request_view(view: PendingRollbackRequestView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class PendingRollbackRequestReport:
    """Totals of pending rollback requests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_pending_rollback_request_report(
    title: str,
    items: list[PendingRollbackRequest],
    clock: Clock,
) -> PendingRollbackRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingRollbackRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_rollback_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def pending_rollback_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
