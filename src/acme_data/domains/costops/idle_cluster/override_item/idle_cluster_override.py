"""Idle cluster overrides: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.forecast.idle_cluster_cycle import idle_cluster_cycle_bucket
from acme_data.domains.costops.idle_cluster.forecast.legacy_idle_cluster_threshold import LegacyIdleClusterThreshold
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class IdleClusterOverrideStatus(StrEnum):
    """Where a idle cluster override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IdleClusterOverride:
    """The record of a idle cluster override and its current status."""

    code: str
    label: str
    cost: float
    phone: str
    region: str
    currency: str
    status: IdleClusterOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterOverrideStatus) -> bool:
        match self.status:
            case IdleClusterOverrideStatus.OPEN:
                return next_ == IdleClusterOverrideStatus.REOPENED
            case IdleClusterOverrideStatus.IN_REVIEW:
                match next_:
                    case IdleClusterOverrideStatus.ARCHIVED:
                        return True
                return False
            case IdleClusterOverrideStatus.RESOLVED:
                return next_ == IdleClusterOverrideStatus.ARCHIVED
            case IdleClusterOverrideStatus.REOPENED:
                match next_:
                    case IdleClusterOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'idle cluster override'} {self.code}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> IdleClusterOverride:
        return IdleClusterOverride(
            code=self.code,
            label=self.label,
            cost=self.cost,
            phone=self.phone,
            region=self.region,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_idle_cluster_override(code: str, label: str) -> IdleClusterOverride:
    """Starts a idle cluster override in status open."""
    return IdleClusterOverride(
        code=code,
        label=label,
        cost=0.0,
        phone="",
        region="",
        currency="",
        status=IdleClusterOverrideStatus.OPEN,
    )


class IdleClusterOverrideRule(Protocol):
    """A rule a idle cluster override must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterOverride) -> list[str]: ...


@dataclass
class IdleClusterOverrideRequiredLabelRule:
    message: str

    def check(self, item: IdleClusterOverride) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterOverridePhoneLengthRule:
    max_length: int

    def check(self, item: IdleClusterOverride) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterOverrideRequiredPhoneRule:
    message: str

    def check(self, item: IdleClusterOverride) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterOverrideRegionLengthRule:
    max_length: int

    def check(self, item: IdleClusterOverride) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterOverrideAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: IdleClusterOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is out of range"]
        return []


@dataclass
class IdleClusterOverrideRequiredRegionRule:
    message: str

    def check(self, item: IdleClusterOverride) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterOverrideValidator:
    """Runs every rule of a idle cluster override."""

    rules: list[IdleClusterOverrideRule]

    def validate(self, item: IdleClusterOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_override_validator() -> IdleClusterOverrideValidator:
    return IdleClusterOverrideValidator(
        rules=[IdleClusterOverrideRequiredLabelRule(message="idle cluster override needs this field"), IdleClusterOverridePhoneLengthRule(max_length=120), IdleClusterOverrideRequiredPhoneRule(message="idle cluster override needs this field"), IdleClusterOverrideRegionLengthRule(max_length=86400), IdleClusterOverrideAllowedPhoneRule(allowed=["batched"]), IdleClusterOverrideRequiredRegionRule(message="idle cluster override needs this field")],
    )


class IdleClusterOverrideFactor(Protocol):
    """One step of the idle cluster override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterOverride, value: float) -> float: ...


@dataclass
class TieredIdleClusterOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedIdleClusterOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentIdleClusterOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IdleClusterOverrideEngine:
    """Runs the idle cluster override steps in order and keeps a trace of each."""

    steps: list[IdleClusterOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IdleClusterOverride) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_idle_cluster_override_engine(flags: Registry) -> IdleClusterOverrideEngine:
    return IdleClusterOverrideEngine(
        steps=[TieredIdleClusterOverrideAdjuster(bounds=[759.0, 7323.0, 7981.0], rates=[1.12, 1.0, 1.04]), FlaggedIdleClusterOverrideAdjuster(flags=flags, flag="idle-cluster-override-seasonal", percent=3.3), PercentIdleClusterOverrideAdjuster(percent=-18.1)],
        trace=[],
        floor=3.5,
        ceiling=77648.3,
    )


@dataclass
class IdleClusterOverrideView:
    """How screens and exports show a idle cluster override."""

    code_text: str
    label: str
    cost: str
    phone_text: str
    region: str
    currency: str
    status_label: str


def to_idle_cluster_override_view(item: IdleClusterOverride) -> IdleClusterOverrideView:
    return IdleClusterOverrideView(
        code_text=item.code,
        label=item.label,
        cost=format(item.cost, ".2f"),
        phone_text=item.phone,
        region=item.region,
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_override_views(items: list[IdleClusterOverride]) -> list[IdleClusterOverrideView]:
    views: list[IdleClusterOverrideView] = []
    for item in items:
        views.append(to_idle_cluster_override_view(item))
    return views


def sum_idle_cluster_override_view(view: IdleClusterOverrideView) -> float:
    parsed_cost = float(view.cost)
    return parsed_cost


def probe_idle_cluster_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_idle_cluster_override_code(code: str) -> str:
    """Puts a idle cluster override code in its canonical ICO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICO-"):
        return clean
    return f"ICO-{clean.replace(' ', '-')}"


def idle_cluster_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def idle_cluster_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_legacy_idle_cluster_thresholds_for_override(
    items: list[LegacyIdleClusterThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_idle_cluster_overrides_from_threshold(
    items: list[LegacyIdleClusterThreshold],
) -> list[IdleClusterOverride]:
    out: list[IdleClusterOverride] = []
    for item in items:
        derived = new_idle_cluster_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_idle_cluster_override(item: IdleClusterOverride) -> str:
    return idle_cluster_cycle_bucket(item.measured_value())
