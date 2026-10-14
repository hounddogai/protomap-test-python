"""Deployment slots: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DeploymentSlotStatus(StrEnum):
    """Where a deployment slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeploymentSlot:
    """A deployment slot as the deployment team keeps it."""

    code: str
    name: str
    drift: float
    threshold: float
    phone: str
    label: str
    status: DeploymentSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeploymentSlotStatus) -> bool:
        match self.status:
            case DeploymentSlotStatus.PROPOSED:
                return next_ == DeploymentSlotStatus.APPROVED
            case DeploymentSlotStatus.APPROVED:
                match next_:
                    case DeploymentSlotStatus.REJECTED | DeploymentSlotStatus.WITHDRAWN:
                        return True
                return False
            case DeploymentSlotStatus.REJECTED:
                match next_:
                    case DeploymentSlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_load(self) -> float:
        return round(self.drift * self.threshold, 2)

    def copy(self) -> DeploymentSlot:
        return DeploymentSlot(
            code=self.code,
            name=self.name,
            drift=self.drift,
            threshold=self.threshold,
            phone=self.phone,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_slot(code: str, name: str) -> DeploymentSlot:
    """Starts a deployment slot in status proposed."""
    return DeploymentSlot(
        code=code,
        name=name,
        drift=0.0,
        threshold=0.0,
        phone="",
        label="",
        status=DeploymentSlotStatus.PROPOSED,
    )


class DeploymentSlotRule(Protocol):
    """A rule a deployment slot must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentSlot) -> list[str]: ...


@dataclass
class DeploymentSlotPhoneLengthRule:
    max_length: int

    def check(self, item: DeploymentSlot) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentSlotCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentSlotRequiredCodeRule:
    message: str

    def check(self, item: DeploymentSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentSlotThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentSlot) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class DeploymentSlotRequiredPhoneRule:
    message: str

    def check(self, item: DeploymentSlot) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentSlotRequiredNameRule:
    message: str

    def check(self, item: DeploymentSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentSlotValidator:
    """Runs every rule of a deployment slot."""

    rules: list[DeploymentSlotRule]

    def validate(self, item: DeploymentSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_slot_validator() -> DeploymentSlotValidator:
    return DeploymentSlotValidator(
        rules=[DeploymentSlotPhoneLengthRule(max_length=3600), DeploymentSlotCodeLengthRule(max_length=64), DeploymentSlotRequiredCodeRule(message="deployment slot needs an entry"), DeploymentSlotThresholdRangeRule(min=8.0, max=3240.7), DeploymentSlotRequiredPhoneRule(message="deployment slot needs this field"), DeploymentSlotRequiredNameRule(message="deployment slot needs this field")],
    )


class DeploymentSlotStep(Protocol):
    """One step of the deployment slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentSlot, value: float) -> float: ...


@dataclass
class RoundingDeploymentSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDeploymentSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameDeploymentSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeploymentSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DeploymentSlotEngine:
    """Runs the deployment slot steps in order and keeps a trace of each."""

    steps: list[DeploymentSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentSlot) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_slot_engine() -> DeploymentSlotEngine:
    return DeploymentSlotEngine(
        steps=[RoundingDeploymentSlotAdjuster(step=0.25), PercentDeploymentSlotAdjuster(percent=20.7), NameDeploymentSlotAdjuster(factors={"retail": 1.04})],
        trace=[],
        floor=4.5,
        ceiling=7258.1,
    )


@dataclass
class DeploymentSlotView:
    """How screens and exports show a deployment slot."""

    code_text: str
    name: str
    drift: str
    threshold: str
    phone: str
    label: str
    status_label: str


def to_deployment_slot_view(item: DeploymentSlot) -> DeploymentSlotView:
    return DeploymentSlotView(
        code_text=item.code,
        name=item.name,
        drift=format(item.drift, ".2f"),
        threshold=format(item.threshold, ".2f"),
        phone=truncate(item.phone, 40),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_deployment_slot_views(items: list[DeploymentSlot]) -> list[DeploymentSlotView]:
    views: list[DeploymentSlotView] = []
    for item in items:
        views.append(to_deployment_slot_view(item))
    return views


def sum_deployment_slot_view(view: DeploymentSlotView) -> float:
    parsed_drift = float(view.drift)
    parsed_threshold = float(view.threshold)
    return parsed_drift + parsed_threshold


def deployment_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_deployment_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def deployment_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
