"""Deployment bundles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DeploymentBundleStatus(StrEnum):
    """Where a deployment bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeploymentBundle:
    """A deployment bundle as the deployment team keeps it."""

    code: str
    label: str
    bytes_scanned: int
    region: str
    starts_at: int
    null_ratio: float
    maximum: float
    version: int
    source: str
    currency: str
    unit: str
    status: DeploymentBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeploymentBundleStatus) -> bool:
        match self.status:
            case DeploymentBundleStatus.IDLE:
                return next_ == DeploymentBundleStatus.WARMING
            case DeploymentBundleStatus.WARMING:
                return next_ == DeploymentBundleStatus.DRAINING or next_ == DeploymentBundleStatus.STOPPED
            case DeploymentBundleStatus.READY:
                match next_:
                    case DeploymentBundleStatus.DRAINING | DeploymentBundleStatus.STOPPED:
                        return True
                return False
            case DeploymentBundleStatus.DRAINING:
                return next_ == DeploymentBundleStatus.STOPPED
        return False

    def move_to(self, next_: DeploymentBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.starts_at) * float(self.version), 2)

    def copy(self) -> DeploymentBundle:
        return DeploymentBundle(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            region=self.region,
            starts_at=self.starts_at,
            null_ratio=self.null_ratio,
            maximum=self.maximum,
            version=self.version,
            source=self.source,
            currency=self.currency,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_deployment_bundle(code: str, label: str) -> DeploymentBundle:
    """Starts a deployment bundle in status idle."""
    return DeploymentBundle(
        code=code,
        label=label,
        bytes_scanned=0,
        region="",
        starts_at=0,
        null_ratio=0.0,
        maximum=0.0,
        version=0,
        source="",
        currency="",
        unit="",
        status=DeploymentBundleStatus.IDLE,
    )


class DeploymentBundleRule(Protocol):
    """A rule a deployment bundle must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentBundle) -> list[str]: ...


@dataclass
class DeploymentBundleLabelLengthRule:
    max_length: int

    def check(self, item: DeploymentBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentBundleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentBundle) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class DeploymentBundleAllowedUnitRule:
    allowed: list[str]

    def check(self, item: DeploymentBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is not allowed"]
        return []


@dataclass
class DeploymentBundleRegionLengthRule:
    max_length: int

    def check(self, item: DeploymentBundle) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentBundleValidator:
    """Runs every rule of a deployment bundle."""

    rules: list[DeploymentBundleRule]

    def validate(self, item: DeploymentBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_bundle_validator() -> DeploymentBundleValidator:
    return DeploymentBundleValidator(
        rules=[DeploymentBundleLabelLengthRule(max_length=80), DeploymentBundleStartsAtRangeRule(min=16, max=80), DeploymentBundleAllowedUnitRule(allowed=["global", "manual", "capped"]), DeploymentBundleRegionLengthRule(max_length=32)],
    )


class DeploymentBundleFactor(Protocol):
    """One step of the deployment bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentBundle, value: float) -> float: ...


@dataclass
class DeploymentBundleStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: DeploymentBundle, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TieredDeploymentBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDeploymentBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDeploymentBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionDeploymentBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: DeploymentBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DeploymentBundleEngine:
    """Runs the deployment bundle steps in order and keeps a trace of each."""

    steps: list[DeploymentBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeploymentBundle) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_deployment_bundle_engine() -> DeploymentBundleEngine:
    return DeploymentBundleEngine(
        steps=[DeploymentBundleStartsAtOffsetAdjuster(weight=1.21), TieredDeploymentBundleAdjuster(bounds=[2738.0, 3665.0, 9515.0, 9622.0], rates=[0.91, 0.98, 1.16, 1.04]), MinimumDeploymentBundleAdjuster(minimum=25.2), RoundingDeploymentBundleAdjuster(step=0.05), RegionDeploymentBundleAdjuster(factors={"retail": 1.13, "west": 1.06, "central": 1.39})],
        trace=[],
        floor=0.7,
        ceiling=86466.0,
    )


@dataclass
class DeploymentBundleView:
    """How screens and exports show a deployment bundle."""

    code: str
    label_text: str
    bytes_scanned: str
    region: str
    starts_at_text: str
    null_ratio_text: str
    maximum_text: str
    version: str
    source: str
    currency_text: str
    unit: str
    status_label: str


def to_deployment_bundle_view(item: DeploymentBundle) -> DeploymentBundleView:
    return DeploymentBundleView(
        code=item.code,
        label_text=item.label,
        bytes_scanned=str(item.bytes_scanned),
        region=item.region,
        starts_at_text=str(item.starts_at),
        null_ratio_text=format(item.null_ratio, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        version=str(item.version),
        source=truncate(item.source, 64),
        currency_text=item.currency,
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_deployment_bundle_views(items: list[DeploymentBundle]) -> list[DeploymentBundleView]:
    views: list[DeploymentBundleView] = []
    for item in items:
        views.append(to_deployment_bundle_view(item))
    return views


def sum_deployment_bundle_view(view: DeploymentBundleView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_starts_at = int(view.starts_at_text)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_bytes_scanned) + float(parsed_starts_at) + parsed_null_ratio


def probe_deployment_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def deployment_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def deployment_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_deployment_bundle(score: float) -> str:
    """Names the band a deployment bundle score falls in."""
    if score < 31.9:
        return "watch"
    if score < 97.9:
        return "ok"
    return "low"
