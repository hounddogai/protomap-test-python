"""Check run assignments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class CheckRunAssignmentStatus(StrEnum):
    """Where a check run assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CheckRunAssignment:
    """A check run assignment. Its code is unique within a tenant."""

    code: str
    label: str
    approved: bool
    ratio: float
    quantity: int
    status: CheckRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CheckRunAssignmentStatus) -> bool:
        match self.status:
            case CheckRunAssignmentStatus.IDLE:
                return next_ == CheckRunAssignmentStatus.READY or next_ == CheckRunAssignmentStatus.DRAINING
            case CheckRunAssignmentStatus.WARMING:
                match next_:
                    case CheckRunAssignmentStatus.READY:
                        return True
                return False
            case CheckRunAssignmentStatus.READY:
                return next_ == CheckRunAssignmentStatus.DRAINING
            case CheckRunAssignmentStatus.DRAINING:
                match next_:
                    case CheckRunAssignmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_value(self) -> float:
        return round(float(self.quantity) - self.ratio, 2)

    def copy(self) -> CheckRunAssignment:
        return CheckRunAssignment(
            code=self.code,
            label=self.label,
            approved=self.approved,
            ratio=self.ratio,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_check_run_assignment(code: str, label: str) -> CheckRunAssignment:
    """Starts a check run assignment in status idle."""
    return CheckRunAssignment(
        code=code,
        label=label,
        approved=False,
        ratio=0.0,
        quantity=0,
        status=CheckRunAssignmentStatus.IDLE,
    )


class CheckRunAssignmentRule(Protocol):
    """A rule a check run assignment must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunAssignment) -> list[str]: ...


@dataclass
class CheckRunAssignmentRequiredCodeRule:
    message: str

    def check(self, item: CheckRunAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: CheckRunAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunAssignmentValidator:
    """Runs every rule of a check run assignment."""

    rules: list[CheckRunAssignmentRule]

    def validate(self, item: CheckRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_assignment_validator() -> CheckRunAssignmentValidator:
    return CheckRunAssignmentValidator(
        rules=[CheckRunAssignmentRequiredCodeRule(message="check run assignment needs a value"), CheckRunAssignmentLabelLengthRule(max_length=16), CheckRunAssignmentCodeLengthRule(max_length=120)],
    )


class CheckRunAssignmentFactor(Protocol):
    """One step of the check run assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunAssignment, value: float) -> float: ...


@dataclass
class LabelCheckRunAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CheckRunAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCheckRunAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunAssignmentRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: CheckRunAssignment, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class MinimumCheckRunAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CheckRunAssignmentEngine:
    """Runs the check run assignment steps in order and keeps a trace of each."""

    steps: list[CheckRunAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CheckRunAssignment) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_check_run_assignment_engine() -> CheckRunAssignmentEngine:
    return CheckRunAssignmentEngine(
        steps=[LabelCheckRunAssignmentAdjuster(factors={"south": 0.81, "online": 1.13}), PercentCheckRunAssignmentAdjuster(percent=11.7), CheckRunAssignmentRatioOffsetAdjuster(weight=1.15), MinimumCheckRunAssignmentAdjuster(minimum=47.5)],
        trace=[],
        floor=4.9,
        ceiling=3994.4,
    )


@dataclass
class CheckRunAssignmentView:
    """How screens and exports show a check run assignment."""

    code: str
    label_text: str
    approved: str
    ratio: str
    quantity: str
    status_label: str


def to_check_run_assignment_view(item: CheckRunAssignment) -> CheckRunAssignmentView:
    return CheckRunAssignmentView(
        code=item.code,
        label_text=truncate(item.label, 120),
        approved=f"{item.approved}",
        ratio=format(item.ratio, ".2f"),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_assignment_views(items: list[CheckRunAssignment]) -> list[CheckRunAssignmentView]:
    views: list[CheckRunAssignmentView] = []
    for item in items:
        views.append(to_check_run_assignment_view(item))
    return views


def sum_check_run_assignment_view(view: CheckRunAssignmentView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_quantity = int(view.quantity)
    return parsed_ratio + float(parsed_quantity)


def check_run_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def check_run_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
