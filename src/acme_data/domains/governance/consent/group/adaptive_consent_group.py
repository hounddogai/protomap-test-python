"""Adaptive consent groups: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveConsentGroupStatus(StrEnum):
    """Where a adaptive consent group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveConsentGroup:
    """The record of a adaptive consent group and its current status."""

    code: str
    label: str
    phone: str
    archived: bool
    owner_id: str
    quantity: int
    status: AdaptiveConsentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConsentGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConsentGroupStatus) -> bool:
        match self.status:
            case AdaptiveConsentGroupStatus.IDLE:
                return next_ == AdaptiveConsentGroupStatus.READY or next_ == AdaptiveConsentGroupStatus.STOPPED
            case AdaptiveConsentGroupStatus.WARMING:
                return next_ == AdaptiveConsentGroupStatus.READY or next_ == AdaptiveConsentGroupStatus.DRAINING
            case AdaptiveConsentGroupStatus.READY:
                return next_ == AdaptiveConsentGroupStatus.DRAINING
            case AdaptiveConsentGroupStatus.DRAINING:
                return next_ == AdaptiveConsentGroupStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveConsentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive consent group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> AdaptiveConsentGroup:
        return AdaptiveConsentGroup(
            code=self.code,
            label=self.label,
            phone=self.phone,
            archived=self.archived,
            owner_id=self.owner_id,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_consent_group(code: str, label: str) -> AdaptiveConsentGroup:
    """Starts a adaptive consent group in status idle."""
    return AdaptiveConsentGroup(
        code=code,
        label=label,
        phone="",
        archived=False,
        owner_id="",
        quantity=0,
        status=AdaptiveConsentGroupStatus.IDLE,
    )


class AdaptiveConsentGroupRule(Protocol):
    """A rule a adaptive consent group must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConsentGroup) -> list[str]: ...


@dataclass
class AdaptiveConsentGroupRequiredOwnerIdRule:
    message: str

    def check(self, item: AdaptiveConsentGroup) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConsentGroupRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveConsentGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConsentGroupPhoneLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsentGroup) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsentGroupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AdaptiveConsentGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class AdaptiveConsentGroupLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsentGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsentGroupValidator:
    """Runs every rule of a adaptive consent group."""

    rules: list[AdaptiveConsentGroupRule]

    def validate(self, item: AdaptiveConsentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveConsentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConsentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_consent_group_validator() -> AdaptiveConsentGroupValidator:
    return AdaptiveConsentGroupValidator(
        rules=[AdaptiveConsentGroupRequiredOwnerIdRule(message="adaptive consent group needs a value"), AdaptiveConsentGroupRequiredLabelRule(message="adaptive consent group needs an entry"), AdaptiveConsentGroupPhoneLengthRule(max_length=64), AdaptiveConsentGroupAllowedLabelRule(allowed=["legacy", "batched", "fallback"]), AdaptiveConsentGroupLabelLengthRule(max_length=86400)],
    )


class AdaptiveConsentGroupFactor(Protocol):
    """One step of the adaptive consent group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveConsentGroup, value: float) -> float: ...


@dataclass
class AdaptiveConsentGroupQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: AdaptiveConsentGroup, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CapAdaptiveConsentGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveConsentGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAdaptiveConsentGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveConsentGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedAdaptiveConsentGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveConsentGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelAdaptiveConsentGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveConsentGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveConsentGroupEngine:
    """Runs the adaptive consent group steps in order and keeps a trace of each."""

    steps: list[AdaptiveConsentGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveConsentGroup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveConsentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_consent_group_engine(flags: Registry) -> AdaptiveConsentGroupEngine:
    return AdaptiveConsentGroupEngine(
        steps=[AdaptiveConsentGroupQuantityOffsetAdjuster(weight=1.24), CapAdaptiveConsentGroupAdjuster(cap=44422.0), PercentAdaptiveConsentGroupAdjuster(percent=-5.9), FlaggedAdaptiveConsentGroupAdjuster(flags=flags, flag="adaptive-consent-group-global", percent=-8.8), LabelAdaptiveConsentGroupAdjuster(factors={"east": 1.07, "north": 1.35})],
        trace=[],
        floor=1.3,
        ceiling=75428.8,
    )


@dataclass
class AdaptiveConsentGroupView:
    """How screens and exports show a adaptive consent group."""

    code: str
    label: str
    phone: str
    archived: str
    owner_id: str
    quantity: str
    status_label: str


def to_adaptive_consent_group_view(item: AdaptiveConsentGroup) -> AdaptiveConsentGroupView:
    return AdaptiveConsentGroupView(
        code=item.code,
        label=truncate(item.label, 120),
        phone=truncate(item.phone, 40),
        archived=f"{item.archived}",
        owner_id=truncate(item.owner_id, 120),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_consent_group_views(items: list[AdaptiveConsentGroup]) -> list[AdaptiveConsentGroupView]:
    views: list[AdaptiveConsentGroupView] = []
    for item in items:
        views.append(to_adaptive_consent_group_view(item))
    return views


def sum_adaptive_consent_group_view(view: AdaptiveConsentGroupView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


def adaptive_consent_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46918.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46918.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_consent_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_adaptive_consent_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-consent-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
