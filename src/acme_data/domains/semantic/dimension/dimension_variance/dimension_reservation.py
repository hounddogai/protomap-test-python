"""Dimension reservations: the record, its validation rules, calculation, views, reports, and policies."""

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
from acme_data.kit.text import normalize, truncate


class DimensionReservationStatus(StrEnum):
    """Where a dimension reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DimensionReservation:
    """The record of a dimension reservation and its current status."""

    code: str
    name: str
    bytes_scanned: int
    source: str
    limit: int
    budget: float
    contact_email: str
    window_days: int
    model_id: str
    amount: float
    column: str
    status: DimensionReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DimensionReservationStatus) -> bool:
        match self.status:
            case DimensionReservationStatus.IDLE:
                match next_:
                    case DimensionReservationStatus.READY | DimensionReservationStatus.STOPPED:
                        return True
                return False
            case DimensionReservationStatus.WARMING:
                return next_ == DimensionReservationStatus.DRAINING
            case DimensionReservationStatus.READY:
                return next_ == DimensionReservationStatus.DRAINING
            case DimensionReservationStatus.DRAINING:
                return next_ == DimensionReservationStatus.STOPPED
        return False

    def move_to(self, next_: DimensionReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.amount * float(self.bytes_scanned), 2)

    def copy(self) -> DimensionReservation:
        return DimensionReservation(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            source=self.source,
            limit=self.limit,
            budget=self.budget,
            contact_email=self.contact_email,
            window_days=self.window_days,
            model_id=self.model_id,
            amount=self.amount,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_dimension_reservation(code: str, name: str) -> DimensionReservation:
    """Starts a dimension reservation in status idle."""
    return DimensionReservation(
        code=code,
        name=name,
        bytes_scanned=0,
        source="",
        limit=0,
        budget=0.0,
        contact_email="",
        window_days=0,
        model_id="",
        amount=0.0,
        column="",
        status=DimensionReservationStatus.IDLE,
    )


class DimensionReservationRule(Protocol):
    """A rule a dimension reservation must pass. Check returns its problems, or none."""

    def check(self, item: DimensionReservation) -> list[str]: ...


@dataclass
class DimensionReservationWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DimensionReservation) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class DimensionReservationLimitRangeRule:
    min: int
    max: int

    def check(self, item: DimensionReservation) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionReservationSourceLengthRule:
    max_length: int

    def check(self, item: DimensionReservation) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionReservationCodeLengthRule:
    max_length: int

    def check(self, item: DimensionReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionReservationBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DimensionReservation) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class DimensionReservationContactEmailLengthRule:
    max_length: int

    def check(self, item: DimensionReservation) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionReservationValidator:
    """Runs every rule of a dimension reservation."""

    rules: list[DimensionReservationRule]

    def validate(self, item: DimensionReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_reservation_validator() -> DimensionReservationValidator:
    return DimensionReservationValidator(
        rules=[DimensionReservationWindowDaysRangeRule(min=32, max=86400), DimensionReservationLimitRangeRule(min=16, max=86400), DimensionReservationSourceLengthRule(max_length=16), DimensionReservationCodeLengthRule(max_length=86400), DimensionReservationBytesScannedRangeRule(min=80, max=3600), DimensionReservationContactEmailLengthRule(max_length=32)],
    )


class DimensionReservationFactor(Protocol):
    """One step of the dimension reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionReservation, value: float) -> float: ...


@dataclass
class RoundingDimensionReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDimensionReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDimensionReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDimensionReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceDimensionReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DimensionReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DimensionReservationEngine:
    """Runs the dimension reservation steps in order and keeps a trace of each."""

    steps: list[DimensionReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DimensionReservation) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[DimensionReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dimension_reservation_engine(flags: Registry) -> DimensionReservationEngine:
    return DimensionReservationEngine(
        steps=[RoundingDimensionReservationAdjuster(step=0.5), MinimumDimensionReservationAdjuster(minimum=13.2), FlaggedDimensionReservationAdjuster(flags=flags, flag="dimension-reservation-manual", percent=-9.8), CapDimensionReservationAdjuster(cap=6678.0), SourceDimensionReservationAdjuster(factors={"east": 1.05, "central": 1.09})],
        trace=[],
        floor=3.5,
        ceiling=70094.9,
    )


@dataclass
class DimensionReservationView:
    """How screens and exports show a dimension reservation."""

    code: str
    name: str
    bytes_scanned: str
    source_text: str
    limit_text: str
    budget: str
    contact_email_text: str
    window_days: str
    model_id: str
    amount_text: str
    column: str
    status_label: str


def to_dimension_reservation_view(item: DimensionReservation) -> DimensionReservationView:
    return DimensionReservationView(
        code=truncate(item.code, 80),
        name=item.name,
        bytes_scanned=str(item.bytes_scanned),
        source_text=item.source,
        limit_text=str(item.limit),
        budget=format(item.budget, ".2f"),
        contact_email_text=item.contact_email,
        window_days=str(item.window_days),
        model_id=item.model_id,
        amount_text=format(item.amount, ".2f"),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_dimension_reservation_views(items: list[DimensionReservation]) -> list[DimensionReservationView]:
    views: list[DimensionReservationView] = []
    for item in items:
        views.append(to_dimension_reservation_view(item))
    return views


def sum_dimension_reservation_view(view: DimensionReservationView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_limit = int(view.limit_text)
    parsed_budget = float(view.budget)
    return float(parsed_bytes_scanned) + float(parsed_limit) + parsed_budget


@dataclass
class DimensionReservationReport:
    """Totals of dimension reservations by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_dimension_reservation_report(
    title: str,
    items: list[DimensionReservation],
    clock: Clock,
) -> DimensionReservationReport:
    groups: dict[str, list[DimensionReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return DimensionReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dimension_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_dimension_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
