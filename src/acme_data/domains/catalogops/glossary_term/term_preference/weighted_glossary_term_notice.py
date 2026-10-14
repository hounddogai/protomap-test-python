"""Weighted glossary term notices: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class WeightedGlossaryTermNoticeStatus(StrEnum):
    """Where a weighted glossary term notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedGlossaryTermNotice:
    """One weighted glossary term notice, with what the planners need to act on it."""

    code: str
    label: str
    grace_days: int
    ratio: float
    capacity: int
    discount: float
    rate: float
    quantity: int
    status: WeightedGlossaryTermNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGlossaryTermNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedGlossaryTermNoticeStatus) -> bool:
        match self.status:
            case WeightedGlossaryTermNoticeStatus.REQUESTED:
                match next_:
                    case WeightedGlossaryTermNoticeStatus.REVOKED:
                        return True
                return False
            case WeightedGlossaryTermNoticeStatus.GRANTED:
                return next_ == WeightedGlossaryTermNoticeStatus.REVOKED
            case WeightedGlossaryTermNoticeStatus.REVOKED:
                return next_ == WeightedGlossaryTermNoticeStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedGlossaryTermNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted glossary term notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_total(self) -> float:
        return round(float(self.quantity) * float(self.grace_days), 2)

    def copy(self) -> WeightedGlossaryTermNotice:
        return WeightedGlossaryTermNotice(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            ratio=self.ratio,
            capacity=self.capacity,
            discount=self.discount,
            rate=self.rate,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_glossary_term_notice(code: str, label: str) -> WeightedGlossaryTermNotice:
    """Starts a weighted glossary term notice in status requested."""
    return WeightedGlossaryTermNotice(
        code=code,
        label=label,
        grace_days=0,
        ratio=0.0,
        capacity=0,
        discount=0.0,
        rate=0.0,
        quantity=0,
        status=WeightedGlossaryTermNoticeStatus.REQUESTED,
    )


class WeightedGlossaryTermNoticeRule(Protocol):
    """A rule a weighted glossary term notice must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGlossaryTermNotice) -> list[str]: ...


@dataclass
class WeightedGlossaryTermNoticeDiscountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedGlossaryTermNotice) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedGlossaryTermNoticeRequiredLabelRule:
    message: str

    def check(self, item: WeightedGlossaryTermNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGlossaryTermNoticeCapacityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGlossaryTermNotice) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedGlossaryTermNoticeLabelLengthRule:
    max_length: int

    def check(self, item: WeightedGlossaryTermNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedGlossaryTermNoticeValidator:
    """Runs every rule of a weighted glossary term notice."""

    rules: list[WeightedGlossaryTermNoticeRule]

    def validate(self, item: WeightedGlossaryTermNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedGlossaryTermNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGlossaryTermNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_glossary_term_notice_validator() -> WeightedGlossaryTermNoticeValidator:
    return WeightedGlossaryTermNoticeValidator(
        rules=[WeightedGlossaryTermNoticeDiscountRangeRule(min=4.5, max=2770.3), WeightedGlossaryTermNoticeRequiredLabelRule(message="weighted glossary term notice needs this field"), WeightedGlossaryTermNoticeCapacityRangeRule(min=16, max=32), WeightedGlossaryTermNoticeLabelLengthRule(max_length=64)],
    )


class WeightedGlossaryTermNoticeStep(Protocol):
    """One step of the weighted glossary term notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGlossaryTermNotice, value: float) -> float: ...


@dataclass
class CapWeightedGlossaryTermNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedGlossaryTermNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedGlossaryTermNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedGlossaryTermNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedGlossaryTermNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedGlossaryTermNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedGlossaryTermNoticeEngine:
    """Runs the weighted glossary term notice steps in order and keeps a trace of each."""

    steps: list[WeightedGlossaryTermNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedGlossaryTermNotice) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[WeightedGlossaryTermNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_glossary_term_notice_engine() -> WeightedGlossaryTermNoticeEngine:
    return WeightedGlossaryTermNoticeEngine(
        steps=[CapWeightedGlossaryTermNoticeAdjuster(cap=13259.0), MinimumWeightedGlossaryTermNoticeAdjuster(minimum=14.1), TieredWeightedGlossaryTermNoticeAdjuster(bounds=[3146.0, 6797.0], rates=[0.84, 0.83])],
        trace=[],
        floor=2.0,
        ceiling=30986.9,
    )


@dataclass
class WeightedGlossaryTermNoticeView:
    """How screens and exports show a weighted glossary term notice."""

    code: str
    label_text: str
    grace_days: str
    ratio_text: str
    capacity: str
    discount_text: str
    rate: str
    quantity_text: str
    status_label: str


def to_weighted_glossary_term_notice_view(item: WeightedGlossaryTermNotice) -> WeightedGlossaryTermNoticeView:
    return WeightedGlossaryTermNoticeView(
        code=truncate(item.code, 40),
        label_text=truncate(item.label, 40),
        grace_days=str(item.grace_days),
        ratio_text=format(item.ratio, ".2f"),
        capacity=str(item.capacity),
        discount_text=format(item.discount, ".2f"),
        rate=format(item.rate, ".2f"),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_glossary_term_notice_views(
    items: list[WeightedGlossaryTermNotice],
) -> list[WeightedGlossaryTermNoticeView]:
    views: list[WeightedGlossaryTermNoticeView] = []
    for item in items:
        views.append(to_weighted_glossary_term_notice_view(item))
    return views


def sum_weighted_glossary_term_notice_view(view: WeightedGlossaryTermNoticeView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_ratio = float(view.ratio_text)
    parsed_capacity = int(view.capacity)
    return float(parsed_grace_days) + parsed_ratio + float(parsed_capacity)


def weighted_glossary_term_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_glossary_term_notice(score: float) -> str:
    """Names the band a weighted glossary term notice score falls in."""
    if score < 35.5:
        return "elevated"
    if score < 52.4:
        return "watch"
    if score < 58.0:
        return "ok"
    return "high"


def weighted_glossary_term_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16642.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16642.0:
            break
        spent += amount
        accepted += 1
    return accepted
