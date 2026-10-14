"""Strict retention groups: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StrictRetentionGroupStatus(StrEnum):
    """Where a strict retention group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictRetentionGroup:
    """A strict retention group. Its code is unique within a tenant."""

    code: str
    name: str
    freshness_hours: int
    minimum: float
    quantity: int
    budget: float
    summary: str
    dataset_id: str
    retries: int
    status: StrictRetentionGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRetentionGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictRetentionGroupStatus) -> bool:
        match self.status:
            case StrictRetentionGroupStatus.IDLE:
                match next_:
                    case StrictRetentionGroupStatus.READY:
                        return True
                return False
            case StrictRetentionGroupStatus.WARMING:
                match next_:
                    case StrictRetentionGroupStatus.DRAINING:
                        return True
                return False
            case StrictRetentionGroupStatus.READY:
                match next_:
                    case StrictRetentionGroupStatus.DRAINING | StrictRetentionGroupStatus.STOPPED:
                        return True
                return False
            case StrictRetentionGroupStatus.DRAINING:
                return next_ == StrictRetentionGroupStatus.STOPPED
        return False

    def move_to(self, next_: StrictRetentionGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict retention group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_value(self) -> float:
        return round(float(self.freshness_hours) * float(self.retries), 2)

    def copy(self) -> StrictRetentionGroup:
        return StrictRetentionGroup(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            minimum=self.minimum,
            quantity=self.quantity,
            budget=self.budget,
            summary=self.summary,
            dataset_id=self.dataset_id,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_retention_group(code: str, name: str) -> StrictRetentionGroup:
    """Starts a strict retention group in status idle."""
    return StrictRetentionGroup(
        code=code,
        name=name,
        freshness_hours=0,
        minimum=0.0,
        quantity=0,
        budget=0.0,
        summary="",
        dataset_id="",
        retries=0,
        status=StrictRetentionGroupStatus.IDLE,
    )


class StrictRetentionGroupRule(Protocol):
    """A rule a strict retention group must pass. Check returns its problems, or none."""

    def check(self, item: StrictRetentionGroup) -> list[str]: ...


@dataclass
class StrictRetentionGroupNameLengthRule:
    max_length: int

    def check(self, item: StrictRetentionGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictRetentionGroupRequiredCodeRule:
    message: str

    def check(self, item: StrictRetentionGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRetentionGroupRequiredSummaryRule:
    message: str

    def check(self, item: StrictRetentionGroup) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRetentionGroupCodePrefixRule:
    prefix: str

    def check(self, item: StrictRetentionGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictRetentionGroupMinimumRangeRule:
    min: float
    max: float

    def check(self, item: StrictRetentionGroup) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictRetentionGroupValidator:
    """Runs every rule of a strict retention group."""

    rules: list[StrictRetentionGroupRule]

    def validate(self, item: StrictRetentionGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictRetentionGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictRetentionGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_retention_group_validator() -> StrictRetentionGroupValidator:
    return StrictRetentionGroupValidator(
        rules=[StrictRetentionGroupNameLengthRule(max_length=16), StrictRetentionGroupRequiredCodeRule(message="strict retention group needs an entry"), StrictRetentionGroupRequiredSummaryRule(message="strict retention group needs a value"), StrictRetentionGroupCodePrefixRule(prefix="X"), StrictRetentionGroupMinimumRangeRule(min=3.8, max=2025.6)],
    )


class StrictRetentionGroupFactor(Protocol):
    """One step of the strict retention group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictRetentionGroup, value: float) -> float: ...


@dataclass
class PercentStrictRetentionGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictRetentionGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictRetentionGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictRetentionGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictRetentionGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictRetentionGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameStrictRetentionGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictRetentionGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumStrictRetentionGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictRetentionGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictRetentionGroupEngine:
    """Runs the strict retention group steps in order and keeps a trace of each."""

    steps: list[StrictRetentionGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictRetentionGroup) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[StrictRetentionGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_retention_group_engine(flags: Registry) -> StrictRetentionGroupEngine:
    return StrictRetentionGroupEngine(
        steps=[PercentStrictRetentionGroupAdjuster(percent=12.9), FlaggedStrictRetentionGroupAdjuster(flags=flags, flag="strict-retention-group-batched", percent=-4.5), RoundingStrictRetentionGroupAdjuster(step=0.25), NameStrictRetentionGroupAdjuster(factors={"online": 1.24}), MinimumStrictRetentionGroupAdjuster(minimum=16.0)],
        trace=[],
        floor=1.5,
        ceiling=69365.9,
    )


@dataclass
class StrictRetentionGroupView:
    """How screens and exports show a strict retention group."""

    code: str
    name_text: str
    freshness_hours: str
    minimum: str
    quantity_text: str
    budget: str
    summary: str
    dataset_id: str
    retries: str
    status_label: str


def to_strict_retention_group_view(item: StrictRetentionGroup) -> StrictRetentionGroupView:
    return StrictRetentionGroupView(
        code=item.code,
        name_text=item.name,
        freshness_hours=str(item.freshness_hours),
        minimum=format(item.minimum, ".2f"),
        quantity_text=str(item.quantity),
        budget=format(item.budget, ".2f"),
        summary=item.summary,
        dataset_id=truncate(item.dataset_id, 120),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_strict_retention_group_views(items: list[StrictRetentionGroup]) -> list[StrictRetentionGroupView]:
    views: list[StrictRetentionGroupView] = []
    for item in items:
        views.append(to_strict_retention_group_view(item))
    return views


def sum_strict_retention_group_view(view: StrictRetentionGroupView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_minimum = float(view.minimum)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_freshness_hours) + parsed_minimum + float(parsed_quantity)


def strict_retention_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def strict_retention_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
