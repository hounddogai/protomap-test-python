"""Tiered join path reservations: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredJoinPathReservationStatus(StrEnum):
    """Where a tiered join path reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredJoinPathReservation:
    """The record of a tiered join path reservation and its current status."""

    code: str
    name: str
    margin: float
    category: str
    quantity: int
    region: str
    cost: float
    status: TieredJoinPathReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredJoinPathReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredJoinPathReservationStatus) -> bool:
        match self.status:
            case TieredJoinPathReservationStatus.DRAFT:
                match next_:
                    case TieredJoinPathReservationStatus.PENDING | TieredJoinPathReservationStatus.SUSPENDED:
                        return True
                return False
            case TieredJoinPathReservationStatus.PENDING:
                match next_:
                    case TieredJoinPathReservationStatus.SUSPENDED | TieredJoinPathReservationStatus.CLOSED:
                        return True
                return False
            case TieredJoinPathReservationStatus.ACTIVE:
                match next_:
                    case TieredJoinPathReservationStatus.SUSPENDED | TieredJoinPathReservationStatus.CLOSED:
                        return True
                return False
            case TieredJoinPathReservationStatus.SUSPENDED:
                return next_ == TieredJoinPathReservationStatus.CLOSED
        return False

    def move_to(self, next_: TieredJoinPathReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered join path reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered join path reservation'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.cost + float(self.quantity), 2)

    def copy(self) -> TieredJoinPathReservation:
        return TieredJoinPathReservation(
            code=self.code,
            name=self.name,
            margin=self.margin,
            category=self.category,
            quantity=self.quantity,
            region=self.region,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_join_path_reservation(code: str, name: str) -> TieredJoinPathReservation:
    """Starts a tiered join path reservation in status draft."""
    return TieredJoinPathReservation(
        code=code,
        name=name,
        margin=0.0,
        category="",
        quantity=0,
        region="",
        cost=0.0,
        status=TieredJoinPathReservationStatus.DRAFT,
    )


class TieredJoinPathReservationRule(Protocol):
    """A rule a tiered join path reservation must pass. Check returns its problems, or none."""

    def check(self, item: TieredJoinPathReservation) -> list[str]: ...


@dataclass
class TieredJoinPathReservationRequiredCodeRule:
    message: str

    def check(self, item: TieredJoinPathReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredJoinPathReservationMarginRangeRule:
    min: float
    max: float

    def check(self, item: TieredJoinPathReservation) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredJoinPathReservationRequiredRegionRule:
    message: str

    def check(self, item: TieredJoinPathReservation) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredJoinPathReservationAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: TieredJoinPathReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is below minimum"]
        return []


@dataclass
class TieredJoinPathReservationCategoryLengthRule:
    max_length: int

    def check(self, item: TieredJoinPathReservation) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredJoinPathReservationValidator:
    """Runs every rule of a tiered join path reservation."""

    rules: list[TieredJoinPathReservationRule]

    def validate(self, item: TieredJoinPathReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredJoinPathReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredJoinPathReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_join_path_reservation_validator() -> TieredJoinPathReservationValidator:
    return TieredJoinPathReservationValidator(
        rules=[TieredJoinPathReservationRequiredCodeRule(message="tiered join path reservation needs an entry"), TieredJoinPathReservationMarginRangeRule(min=6.9, max=636.6), TieredJoinPathReservationRequiredRegionRule(message="tiered join path reservation needs this field"), TieredJoinPathReservationAllowedCategoryRule(allowed=[]), TieredJoinPathReservationCategoryLengthRule(max_length=86400)],
    )


class TieredJoinPathReservationStep(Protocol):
    """One step of the tiered join path reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredJoinPathReservation, value: float) -> float: ...


@dataclass
class RoundingTieredJoinPathReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredJoinPathReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTieredJoinPathReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredJoinPathReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTieredJoinPathReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredJoinPathReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryTieredJoinPathReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: TieredJoinPathReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredJoinPathReservationEngine:
    """Runs the tiered join path reservation steps in order and keeps a trace of each."""

    steps: list[TieredJoinPathReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredJoinPathReservation) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[TieredJoinPathReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_join_path_reservation_engine() -> TieredJoinPathReservationEngine:
    return TieredJoinPathReservationEngine(
        steps=[RoundingTieredJoinPathReservationAdjuster(step=1.0), CapTieredJoinPathReservationAdjuster(cap=45600.0), TieredTieredJoinPathReservationAdjuster(bounds=[496.0, 3027.0, 3765.0], rates=[1.11, 0.96, 0.86]), CategoryTieredJoinPathReservationAdjuster(factors={"online": 1.17, "retail": 1.29})],
        trace=[],
        floor=1.7,
        ceiling=20497.9,
    )


@dataclass
class TieredJoinPathReservationReport:
    """Totals of tiered join path reservations by category."""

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


def build_tiered_join_path_reservation_report(
    title: str,
    items: list[TieredJoinPathReservation],
    clock: Clock,
) -> TieredJoinPathReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredJoinPathReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_tiered_join_path_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-join-path-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_join_path_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def tiered_join_path_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
