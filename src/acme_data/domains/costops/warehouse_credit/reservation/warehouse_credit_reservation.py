"""Warehouse credit reservations: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WarehouseCreditReservationStatus(StrEnum):
    """Where a warehouse credit reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WarehouseCreditReservation:
    """One warehouse credit reservation, with what the planners need to act on it."""

    code: str
    name: str
    label: str
    cost: float
    rate: float
    amount: float
    retries: int
    archived: bool
    batch_size: int
    status: WarehouseCreditReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditReservationStatus) -> bool:
        match self.status:
            case WarehouseCreditReservationStatus.CREATED:
                return next_ == WarehouseCreditReservationStatus.VALIDATED or next_ == WarehouseCreditReservationStatus.PUBLISHED
            case WarehouseCreditReservationStatus.VALIDATED:
                return next_ == WarehouseCreditReservationStatus.RETIRED
            case WarehouseCreditReservationStatus.PUBLISHED:
                return next_ == WarehouseCreditReservationStatus.RETIRED
        return False

    def move_to(self, next_: WarehouseCreditReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(self.rate + self.amount, 2)

    def copy(self) -> WarehouseCreditReservation:
        return WarehouseCreditReservation(
            code=self.code,
            name=self.name,
            label=self.label,
            cost=self.cost,
            rate=self.rate,
            amount=self.amount,
            retries=self.retries,
            archived=self.archived,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_warehouse_credit_reservation(code: str, name: str) -> WarehouseCreditReservation:
    """Starts a warehouse credit reservation in status created."""
    return WarehouseCreditReservation(
        code=code,
        name=name,
        label="",
        cost=0.0,
        rate=0.0,
        amount=0.0,
        retries=0,
        archived=False,
        batch_size=0,
        status=WarehouseCreditReservationStatus.CREATED,
    )


class WarehouseCreditReservationRule(Protocol):
    """A rule a warehouse credit reservation must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditReservation) -> list[str]: ...


@dataclass
class WarehouseCreditReservationCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditReservationRateRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditReservation) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditReservationRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditReservationNameLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditReservationRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditReservation) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditReservationCostRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditReservation) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditReservationValidator:
    """Runs every rule of a warehouse credit reservation."""

    rules: list[WarehouseCreditReservationRule]

    def validate(self, item: WarehouseCreditReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_reservation_validator() -> WarehouseCreditReservationValidator:
    return WarehouseCreditReservationValidator(
        rules=[WarehouseCreditReservationCodeLengthRule(max_length=32), WarehouseCreditReservationRateRangeRule(min=8.9, max=635.1), WarehouseCreditReservationRequiredCodeRule(message="warehouse credit reservation needs an entry"), WarehouseCreditReservationNameLengthRule(max_length=3600), WarehouseCreditReservationRetriesRangeRule(min=255, max=3600), WarehouseCreditReservationCostRangeRule(min=2.0, max=972.2)],
    )


class WarehouseCreditReservationAdjuster(Protocol):
    """One step of the warehouse credit reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditReservation, value: float) -> float: ...


@dataclass
class PercentWarehouseCreditReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWarehouseCreditReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameWarehouseCreditReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: WarehouseCreditReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WarehouseCreditReservationBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: WarehouseCreditReservation, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class WarehouseCreditReservationEngine:
    """Runs the warehouse credit reservation steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WarehouseCreditReservation) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[WarehouseCreditReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_warehouse_credit_reservation_engine() -> WarehouseCreditReservationEngine:
    return WarehouseCreditReservationEngine(
        steps=[PercentWarehouseCreditReservationAdjuster(percent=-21.0), TieredWarehouseCreditReservationAdjuster(bounds=[1637.0, 4618.0, 8516.0], rates=[1.03, 1.06, 1.08]), NameWarehouseCreditReservationAdjuster(factors={"west": 1.02, "online": 1.37, "retail": 0.84}), WarehouseCreditReservationBatchSizeOffsetAdjuster(weight=1.57)],
        trace=[],
        floor=5.0,
        ceiling=14038.5,
    )


@dataclass
class WarehouseCreditReservationView:
    """How screens and exports show a warehouse credit reservation."""

    code_text: str
    name_text: str
    label_text: str
    cost: str
    rate: str
    amount: str
    retries_text: str
    archived: str
    batch_size_text: str
    status_label: str


def to_warehouse_credit_reservation_view(item: WarehouseCreditReservation) -> WarehouseCreditReservationView:
    return WarehouseCreditReservationView(
        code_text=truncate(item.code, 40),
        name_text=item.name,
        label_text=item.label,
        cost=format(item.cost, ".2f"),
        rate=format(item.rate, ".2f"),
        amount=format(item.amount, ".2f"),
        retries_text=str(item.retries),
        archived=f"{item.archived}",
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_reservation_views(
    items: list[WarehouseCreditReservation],
) -> list[WarehouseCreditReservationView]:
    views: list[WarehouseCreditReservationView] = []
    for item in items:
        views.append(to_warehouse_credit_reservation_view(item))
    return views


def sum_warehouse_credit_reservation_view(view: WarehouseCreditReservationView) -> float:
    parsed_cost = float(view.cost)
    parsed_rate = float(view.rate)
    parsed_amount = float(view.amount)
    return parsed_cost + parsed_rate + parsed_amount


@dataclass
class WarehouseCreditReservationReport:
    """Totals of warehouse credit reservations by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_warehouse_credit_reservation_report(
    title: str,
    items: list[WarehouseCreditReservation],
    clock: Clock,
) -> WarehouseCreditReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def warehouse_credit_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def warehouse_credit_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
