"""Adaptive shadow quotas: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveShadowQuotaStatus(StrEnum):
    """Where a adaptive shadow quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveShadowQuota:
    """A adaptive shadow quota as the shadow team keeps it."""

    code: str
    label: str
    attributes: dict[str, str]
    timezone: str
    weight: float
    quantity: int
    freshness_hours: int
    unit: str
    status: AdaptiveShadowQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveShadowQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveShadowQuotaStatus) -> bool:
        match self.status:
            case AdaptiveShadowQuotaStatus.IDLE:
                match next_:
                    case AdaptiveShadowQuotaStatus.READY | AdaptiveShadowQuotaStatus.STOPPED:
                        return True
                return False
            case AdaptiveShadowQuotaStatus.WARMING:
                match next_:
                    case AdaptiveShadowQuotaStatus.READY:
                        return True
                return False
            case AdaptiveShadowQuotaStatus.READY:
                return next_ == AdaptiveShadowQuotaStatus.DRAINING or next_ == AdaptiveShadowQuotaStatus.STOPPED
            case AdaptiveShadowQuotaStatus.DRAINING:
                return next_ == AdaptiveShadowQuotaStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveShadowQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive shadow quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(self.weight + float(self.freshness_hours), 2)

    def copy(self) -> AdaptiveShadowQuota:
        return AdaptiveShadowQuota(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            timezone=self.timezone,
            weight=self.weight,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_shadow_quota(code: str, label: str) -> AdaptiveShadowQuota:
    """Starts a adaptive shadow quota in status idle."""
    return AdaptiveShadowQuota(
        code=code,
        label=label,
        attributes={},
        timezone="",
        weight=0.0,
        quantity=0,
        freshness_hours=0,
        unit="",
        status=AdaptiveShadowQuotaStatus.IDLE,
    )


class AdaptiveShadowQuotaRule(Protocol):
    """A rule a adaptive shadow quota must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveShadowQuota) -> list[str]: ...


@dataclass
class AdaptiveShadowQuotaFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveShadowQuota) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveShadowQuotaTimezoneLengthRule:
    max_length: int

    def check(self, item: AdaptiveShadowQuota) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveShadowQuotaLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveShadowQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveShadowQuotaRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveShadowQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveShadowQuotaRequiredTimezoneRule:
    message: str

    def check(self, item: AdaptiveShadowQuota) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveShadowQuotaValidator:
    """Runs every rule of a adaptive shadow quota."""

    rules: list[AdaptiveShadowQuotaRule]

    def validate(self, item: AdaptiveShadowQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveShadowQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveShadowQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_shadow_quota_validator() -> AdaptiveShadowQuotaValidator:
    return AdaptiveShadowQuotaValidator(
        rules=[AdaptiveShadowQuotaFreshnessHoursRangeRule(min=80, max=255), AdaptiveShadowQuotaTimezoneLengthRule(max_length=64), AdaptiveShadowQuotaLabelLengthRule(max_length=1000), AdaptiveShadowQuotaRequiredCodeRule(message="adaptive shadow quota needs a value"), AdaptiveShadowQuotaRequiredTimezoneRule(message="adaptive shadow quota needs this field")],
    )


class AdaptiveShadowQuotaModifier(Protocol):
    """One step of the adaptive shadow quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveShadowQuota, value: float) -> float: ...


@dataclass
class UnitAdaptiveShadowQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: AdaptiveShadowQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAdaptiveShadowQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveShadowQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveShadowQuotaFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: AdaptiveShadowQuota, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentAdaptiveShadowQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveShadowQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveShadowQuotaEngine:
    """Runs the adaptive shadow quota steps in order and keeps a trace of each."""

    steps: list[AdaptiveShadowQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveShadowQuota) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveShadowQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_shadow_quota_engine() -> AdaptiveShadowQuotaEngine:
    return AdaptiveShadowQuotaEngine(
        steps=[UnitAdaptiveShadowQuotaAdjuster(factors={"retail": 0.94}), MinimumAdaptiveShadowQuotaAdjuster(minimum=35.2), AdaptiveShadowQuotaFreshnessHoursOffsetAdjuster(weight=0.1), PercentAdaptiveShadowQuotaAdjuster(percent=8.1)],
        trace=[],
        floor=2.5,
        ceiling=60145.2,
    )


@dataclass
class AdaptiveShadowQuotaView:
    """How screens and exports show a adaptive shadow quota."""

    code: str
    label: str
    timezone_text: str
    weight: str
    quantity_text: str
    freshness_hours: str
    unit_text: str
    status_label: str


def to_adaptive_shadow_quota_view(item: AdaptiveShadowQuota) -> AdaptiveShadowQuotaView:
    return AdaptiveShadowQuotaView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 40),
        timezone_text=truncate(item.timezone, 80),
        weight=format(item.weight, ".2f"),
        quantity_text=str(item.quantity),
        freshness_hours=str(item.freshness_hours),
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_shadow_quota_views(items: list[AdaptiveShadowQuota]) -> list[AdaptiveShadowQuotaView]:
    views: list[AdaptiveShadowQuotaView] = []
    for item in items:
        views.append(to_adaptive_shadow_quota_view(item))
    return views


def sum_adaptive_shadow_quota_view(view: AdaptiveShadowQuotaView) -> float:
    parsed_weight = float(view.weight)
    parsed_quantity = int(view.quantity_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_weight + float(parsed_quantity) + float(parsed_freshness_hours)


def adaptive_shadow_quota_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_adaptive_shadow_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-shadow-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_adaptive_shadow_quota_code(code: str) -> str:
    """Puts a adaptive shadow quota code in its canonical ASQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASQ-"):
        return clean
    return f"ASQ-{clean.replace(' ', '-')}"
