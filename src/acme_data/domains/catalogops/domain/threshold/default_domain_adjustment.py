"""Default domain adjustments: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.steward_adjustment.fallback_steward_adjustment import (
    FallbackStewardAdjustment,
)
from acme_data.domains.catalogops.steward.steward_adjustment.strict_steward_estimate import (
    classify_strict_steward_estimate,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultDomainAdjustmentStatus(StrEnum):
    """Where a default domain adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultDomainAdjustment:
    """One default domain adjustment, with what the planners need to act on it."""

    code: str
    label: str
    minimum: float
    partition: str
    maximum: float
    version: int
    region: str
    visible: bool
    ceiling: float
    contact_email: str
    column: str
    status: DefaultDomainAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDomainAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultDomainAdjustmentStatus) -> bool:
        match self.status:
            case DefaultDomainAdjustmentStatus.IDLE:
                return next_ == DefaultDomainAdjustmentStatus.WARMING or next_ == DefaultDomainAdjustmentStatus.STOPPED
            case DefaultDomainAdjustmentStatus.WARMING:
                match next_:
                    case DefaultDomainAdjustmentStatus.DRAINING:
                        return True
                return False
            case DefaultDomainAdjustmentStatus.READY:
                match next_:
                    case DefaultDomainAdjustmentStatus.STOPPED:
                        return True
                return False
            case DefaultDomainAdjustmentStatus.DRAINING:
                return next_ == DefaultDomainAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: DefaultDomainAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default domain adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_volume(self) -> float:
        return round(self.minimum - self.ceiling, 2)

    def copy(self) -> DefaultDomainAdjustment:
        return DefaultDomainAdjustment(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            partition=self.partition,
            maximum=self.maximum,
            version=self.version,
            region=self.region,
            visible=self.visible,
            ceiling=self.ceiling,
            contact_email=self.contact_email,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_domain_adjustment(code: str, label: str) -> DefaultDomainAdjustment:
    """Starts a default domain adjustment in status idle."""
    return DefaultDomainAdjustment(
        code=code,
        label=label,
        minimum=0.0,
        partition="",
        maximum=0.0,
        version=0,
        region="",
        visible=False,
        ceiling=0.0,
        contact_email="",
        column="",
        status=DefaultDomainAdjustmentStatus.IDLE,
    )


class DefaultDomainAdjustmentRule(Protocol):
    """A rule a default domain adjustment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDomainAdjustment) -> list[str]: ...


@dataclass
class DefaultDomainAdjustmentPartitionLengthRule:
    max_length: int

    def check(self, item: DefaultDomainAdjustment) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDomainAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: DefaultDomainAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDomainAdjustmentRegionLengthRule:
    max_length: int

    def check(self, item: DefaultDomainAdjustment) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDomainAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: DefaultDomainAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultDomainAdjustmentVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultDomainAdjustment) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class DefaultDomainAdjustmentRequiredRegionRule:
    message: str

    def check(self, item: DefaultDomainAdjustment) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDomainAdjustmentValidator:
    """Runs every rule of a default domain adjustment."""

    rules: list[DefaultDomainAdjustmentRule]

    def validate(self, item: DefaultDomainAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDomainAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDomainAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_domain_adjustment_validator() -> DefaultDomainAdjustmentValidator:
    return DefaultDomainAdjustmentValidator(
        rules=[DefaultDomainAdjustmentPartitionLengthRule(max_length=3600), DefaultDomainAdjustmentRequiredCodeRule(message="default domain adjustment needs this field"), DefaultDomainAdjustmentRegionLengthRule(max_length=3600), DefaultDomainAdjustmentCodePrefixRule(prefix="Q"), DefaultDomainAdjustmentVersionRangeRule(min=80, max=120), DefaultDomainAdjustmentRequiredRegionRule(message="default domain adjustment needs an entry")],
    )


class DefaultDomainAdjustmentModifier(Protocol):
    """One step of the default domain adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDomainAdjustment, value: float) -> float: ...


@dataclass
class CapDefaultDomainAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultDomainAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultDomainAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultDomainAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionDefaultDomainAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: DefaultDomainAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultDomainAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultDomainAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultDomainAdjustmentVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: DefaultDomainAdjustment, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class DefaultDomainAdjustmentEngine:
    """Runs the default domain adjustment steps in order and keeps a trace of each."""

    steps: list[DefaultDomainAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultDomainAdjustment) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[DefaultDomainAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_domain_adjustment_engine() -> DefaultDomainAdjustmentEngine:
    return DefaultDomainAdjustmentEngine(
        steps=[CapDefaultDomainAdjustmentAdjuster(cap=17047.0), MinimumDefaultDomainAdjustmentAdjuster(minimum=34.9), RegionDefaultDomainAdjustmentAdjuster(factors={"south": 1.08, "east": 0.91}), PercentDefaultDomainAdjustmentAdjuster(percent=9.5), DefaultDomainAdjustmentVersionOffsetAdjuster(weight=0.42)],
        trace=[],
        floor=4.1,
        ceiling=99439.2,
    )


@dataclass
class DefaultDomainAdjustmentView:
    """How screens and exports show a default domain adjustment."""

    code_text: str
    label: str
    minimum: str
    partition_text: str
    maximum_text: str
    version_text: str
    region_text: str
    visible: str
    ceiling: str
    contact_email: str
    column: str
    status_label: str


def to_default_domain_adjustment_view(item: DefaultDomainAdjustment) -> DefaultDomainAdjustmentView:
    return DefaultDomainAdjustmentView(
        code_text=truncate(item.code, 120),
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        partition_text=truncate(item.partition, 120),
        maximum_text=format(item.maximum, ".2f"),
        version_text=str(item.version),
        region_text=item.region,
        visible=f"{item.visible}",
        ceiling=format(item.ceiling, ".2f"),
        contact_email=truncate(item.contact_email, 80),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_default_domain_adjustment_views(items: list[DefaultDomainAdjustment]) -> list[DefaultDomainAdjustmentView]:
    views: list[DefaultDomainAdjustmentView] = []
    for item in items:
        views.append(to_default_domain_adjustment_view(item))
    return views


def sum_default_domain_adjustment_view(view: DefaultDomainAdjustmentView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_maximum = float(view.maximum_text)
    parsed_version = int(view.version_text)
    return parsed_minimum + parsed_maximum + float(parsed_version)


def probe_default_domain_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-domain-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def default_domain_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_default_domain_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_domain_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96789.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96789.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_steward_adjustments_for_adjustment(
    items: list[FallbackStewardAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_domain_adjustments_from_adjustment(
    items: list[FallbackStewardAdjustment],
) -> list[DefaultDomainAdjustment]:
    out: list[DefaultDomainAdjustment] = []
    for item in items:
        derived = new_default_domain_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_default_domain_adjustment(item: DefaultDomainAdjustment) -> str:
    return classify_strict_steward_estimate(item.net_volume())
