"""Throttle reservations: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ThrottleReservationStatus(StrEnum):
    """Where a throttle reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ThrottleReservation:
    """A throttle reservation as the throttle team keeps it."""

    code: str
    label: str
    phone: str
    ratio: float
    quantity: int
    category: str
    status: ThrottleReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ThrottleReservationStatus) -> bool:
        match self.status:
            case ThrottleReservationStatus.OPEN:
                match next_:
                    case ThrottleReservationStatus.IN_REVIEW | ThrottleReservationStatus.ARCHIVED:
                        return True
                return False
            case ThrottleReservationStatus.IN_REVIEW:
                match next_:
                    case ThrottleReservationStatus.RESOLVED:
                        return True
                return False
            case ThrottleReservationStatus.RESOLVED:
                match next_:
                    case ThrottleReservationStatus.REOPENED | ThrottleReservationStatus.ARCHIVED:
                        return True
                return False
            case ThrottleReservationStatus.REOPENED:
                return next_ == ThrottleReservationStatus.ARCHIVED
        return False

    def move_to(self, next_: ThrottleReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.quantity) * self.ratio, 2)

    def copy(self) -> ThrottleReservation:
        return ThrottleReservation(
            code=self.code,
            label=self.label,
            phone=self.phone,
            ratio=self.ratio,
            quantity=self.quantity,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_throttle_reservation(code: str, label: str) -> ThrottleReservation:
    """Starts a throttle reservation in status open."""
    return ThrottleReservation(
        code=code,
        label=label,
        phone="",
        ratio=0.0,
        quantity=0,
        category="",
        status=ThrottleReservationStatus.OPEN,
    )


class ThrottleReservationRule(Protocol):
    """A rule a throttle reservation must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleReservation) -> list[str]: ...


@dataclass
class ThrottleReservationRequiredCodeRule:
    message: str

    def check(self, item: ThrottleReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleReservationCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleReservationRequiredLabelRule:
    message: str

    def check(self, item: ThrottleReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleReservationValidator:
    """Runs every rule of a throttle reservation."""

    rules: list[ThrottleReservationRule]

    def validate(self, item: ThrottleReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_reservation_validator() -> ThrottleReservationValidator:
    return ThrottleReservationValidator(
        rules=[ThrottleReservationRequiredCodeRule(message="throttle reservation needs this field"), ThrottleReservationCodePrefixRule(prefix="Q"), ThrottleReservationRequiredLabelRule(message="throttle reservation needs this field")],
    )


class ThrottleReservationStep(Protocol):
    """One step of the throttle reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleReservation, value: float) -> float: ...


@dataclass
class TieredThrottleReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumThrottleReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingThrottleReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ThrottleReservationRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ThrottleReservation, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class ThrottleReservationEngine:
    """Runs the throttle reservation steps in order and keeps a trace of each."""

    steps: list[ThrottleReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ThrottleReservation) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[ThrottleReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_throttle_reservation_engine() -> ThrottleReservationEngine:
    return ThrottleReservationEngine(
        steps=[TieredThrottleReservationAdjuster(bounds=[2131.0, 4321.0], rates=[0.9, 0.81]), MinimumThrottleReservationAdjuster(minimum=1.1), RoundingThrottleReservationAdjuster(step=0.05), ThrottleReservationRatioOffsetAdjuster(weight=1.49)],
        trace=[],
        floor=1.0,
        ceiling=49452.7,
    )


@dataclass
class ThrottleReservationView:
    """How screens and exports show a throttle reservation."""

    code_text: str
    label: str
    phone_text: str
    ratio_text: str
    quantity_text: str
    category: str
    status_label: str


def to_throttle_reservation_view(item: ThrottleReservation) -> ThrottleReservationView:
    return ThrottleReservationView(
        code_text=item.code,
        label=truncate(item.label, 80),
        phone_text=item.phone,
        ratio_text=format(item.ratio, ".2f"),
        quantity_text=str(item.quantity),
        category=truncate(item.category, 120),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_reservation_views(items: list[ThrottleReservation]) -> list[ThrottleReservationView]:
    views: list[ThrottleReservationView] = []
    for item in items:
        views.append(to_throttle_reservation_view(item))
    return views


def sum_throttle_reservation_view(view: ThrottleReservationView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_quantity = int(view.quantity_text)
    return parsed_ratio + float(parsed_quantity)


@dataclass
class ThrottleReservationReport:
    """Totals of throttle reservations by category."""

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


def build_throttle_reservation_report(
    title: str,
    items: list[ThrottleReservation],
    clock: Clock,
) -> ThrottleReservationReport:
    groups: dict[str, list[ThrottleReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ThrottleReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return ThrottleReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def throttle_reservation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def throttle_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3449.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3449.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_throttle_reservation(score: float) -> str:
    """Names the band a throttle reservation score falls in."""
    if score < 49.0:
        return "low"
    if score < 81.1:
        return "elevated"
    if score < 88.6:
        return "minimal"
    if score < 91.2:
        return "ok"
    return "medium"


def normalize_throttle_reservation_code(code: str) -> str:
    """Puts a throttle reservation code in its canonical TR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TR-"):
        return clean
    return f"TR-{clean.replace(' ', '-')}"
