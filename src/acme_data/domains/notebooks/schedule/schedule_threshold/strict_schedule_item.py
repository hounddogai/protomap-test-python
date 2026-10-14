"""Strict schedule items: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class StrictScheduleItemStatus(StrEnum):
    """Where a strict schedule item is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictScheduleItem:
    """A strict schedule item as the schedule team keeps it."""

    code: str
    label: str
    tags: list[str]
    unit: str
    accuracy: float
    retries: int
    status: StrictScheduleItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictScheduleItemStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictScheduleItemStatus) -> bool:
        match self.status:
            case StrictScheduleItemStatus.CREATED:
                return next_ == StrictScheduleItemStatus.VALIDATED
            case StrictScheduleItemStatus.VALIDATED:
                match next_:
                    case StrictScheduleItemStatus.RETIRED:
                        return True
                return False
            case StrictScheduleItemStatus.PUBLISHED:
                match next_:
                    case StrictScheduleItemStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictScheduleItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict schedule item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict schedule item'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.accuracy * float(self.retries), 2)

    def copy(self) -> StrictScheduleItem:
        return StrictScheduleItem(
            code=self.code,
            label=self.label,
            tags=self.tags,
            unit=self.unit,
            accuracy=self.accuracy,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_schedule_item(code: str, label: str) -> StrictScheduleItem:
    """Starts a strict schedule item in status created."""
    return StrictScheduleItem(
        code=code,
        label=label,
        tags=[],
        unit="",
        accuracy=0.0,
        retries=0,
        status=StrictScheduleItemStatus.CREATED,
    )


class StrictScheduleItemRule(Protocol):
    """A rule a strict schedule item must pass. Check returns its problems, or none."""

    def check(self, item: StrictScheduleItem) -> list[str]: ...


@dataclass
class StrictScheduleItemRequiredLabelRule:
    message: str

    def check(self, item: StrictScheduleItem) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictScheduleItemLabelLengthRule:
    max_length: int

    def check(self, item: StrictScheduleItem) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictScheduleItemAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: StrictScheduleItem) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictScheduleItemCodeLengthRule:
    max_length: int

    def check(self, item: StrictScheduleItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictScheduleItemRetriesRangeRule:
    min: int
    max: int

    def check(self, item: StrictScheduleItem) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictScheduleItemValidator:
    """Runs every rule of a strict schedule item."""

    rules: list[StrictScheduleItemRule]

    def validate(self, item: StrictScheduleItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictScheduleItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictScheduleItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_schedule_item_validator() -> StrictScheduleItemValidator:
    return StrictScheduleItemValidator(
        rules=[StrictScheduleItemRequiredLabelRule(message="strict schedule item needs this field"), StrictScheduleItemLabelLengthRule(max_length=1000), StrictScheduleItemAccuracyRangeRule(min=4.9, max=2345.0), StrictScheduleItemCodeLengthRule(max_length=16), StrictScheduleItemRetriesRangeRule(min=64, max=64)],
    )


class StrictScheduleItemModifier(Protocol):
    """One step of the strict schedule item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictScheduleItem, value: float) -> float: ...


@dataclass
class TieredStrictScheduleItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictScheduleItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictScheduleItemRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: StrictScheduleItem, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class UnitStrictScheduleItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: StrictScheduleItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictScheduleItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictScheduleItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictScheduleItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictScheduleItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictScheduleItemEngine:
    """Runs the strict schedule item steps in order and keeps a trace of each."""

    steps: list[StrictScheduleItemModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictScheduleItem) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[StrictScheduleItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_schedule_item_engine(flags: Registry) -> StrictScheduleItemEngine:
    return StrictScheduleItemEngine(
        steps=[TieredStrictScheduleItemAdjuster(bounds=[639.0, 3409.0, 9378.0], rates=[0.9, 1.17, 0.89]), StrictScheduleItemRetriesOffsetAdjuster(weight=1.04), UnitStrictScheduleItemAdjuster(factors={"east": 0.89, "online": 1.33, "central": 0.99}), PercentStrictScheduleItemAdjuster(percent=-14.9), FlaggedStrictScheduleItemAdjuster(flags=flags, flag="strict-schedule-item-adaptive", percent=8.4)],
        trace=[],
        floor=4.5,
        ceiling=45120.7,
    )


@dataclass
class StrictScheduleItemView:
    """How screens and exports show a strict schedule item."""

    code: str
    label: str
    unit: str
    accuracy: str
    retries: str
    status_label: str


def to_strict_schedule_item_view(item: StrictScheduleItem) -> StrictScheduleItemView:
    return StrictScheduleItemView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 64),
        unit=truncate(item.unit, 120),
        accuracy=format(item.accuracy, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_strict_schedule_item_views(items: list[StrictScheduleItem]) -> list[StrictScheduleItemView]:
    views: list[StrictScheduleItemView] = []
    for item in items:
        views.append(to_strict_schedule_item_view(item))
    return views


def sum_strict_schedule_item_view(view: StrictScheduleItemView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_retries = int(view.retries)
    return parsed_accuracy + float(parsed_retries)


def strict_schedule_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def strict_schedule_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
