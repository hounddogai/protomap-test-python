"""Legacy consumer lag variances: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.bundle.topic_checkpoint import TopicCheckpoint, classify_topic_checkpoint
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyConsumerLagVarianceStatus(StrEnum):
    """Where a legacy consumer lag variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyConsumerLagVariance:
    """A legacy consumer lag variance as the consumer lag team keeps it."""

    code: str
    title: str
    freshness_hours: int
    drift: float
    bytes_scanned: int
    unit: str
    region: str
    grace_days: int
    status: LegacyConsumerLagVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConsumerLagVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyConsumerLagVarianceStatus) -> bool:
        match self.status:
            case LegacyConsumerLagVarianceStatus.DRAFT:
                return next_ == LegacyConsumerLagVarianceStatus.PENDING or next_ == LegacyConsumerLagVarianceStatus.SUSPENDED
            case LegacyConsumerLagVarianceStatus.PENDING:
                match next_:
                    case LegacyConsumerLagVarianceStatus.ACTIVE | LegacyConsumerLagVarianceStatus.CLOSED:
                        return True
                return False
            case LegacyConsumerLagVarianceStatus.ACTIVE:
                return next_ == LegacyConsumerLagVarianceStatus.CLOSED
            case LegacyConsumerLagVarianceStatus.SUSPENDED:
                match next_:
                    case LegacyConsumerLagVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyConsumerLagVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy consumer lag variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_volume(self) -> float:
        return round(float(self.grace_days) * self.drift, 2)

    def copy(self) -> LegacyConsumerLagVariance:
        return LegacyConsumerLagVariance(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            drift=self.drift,
            bytes_scanned=self.bytes_scanned,
            unit=self.unit,
            region=self.region,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_consumer_lag_variance(code: str, title: str) -> LegacyConsumerLagVariance:
    """Starts a legacy consumer lag variance in status draft."""
    return LegacyConsumerLagVariance(
        code=code,
        title=title,
        freshness_hours=0,
        drift=0.0,
        bytes_scanned=0,
        unit="",
        region="",
        grace_days=0,
        status=LegacyConsumerLagVarianceStatus.DRAFT,
    )


class LegacyConsumerLagVarianceRule(Protocol):
    """A rule a legacy consumer lag variance must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConsumerLagVariance) -> list[str]: ...


@dataclass
class LegacyConsumerLagVarianceRequiredUnitRule:
    message: str

    def check(self, item: LegacyConsumerLagVariance) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsumerLagVarianceCodePrefixRule:
    prefix: str

    def check(self, item: LegacyConsumerLagVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyConsumerLagVarianceDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyConsumerLagVariance) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LegacyConsumerLagVarianceBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LegacyConsumerLagVariance) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class LegacyConsumerLagVarianceCodeLengthRule:
    max_length: int

    def check(self, item: LegacyConsumerLagVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyConsumerLagVarianceValidator:
    """Runs every rule of a legacy consumer lag variance."""

    rules: list[LegacyConsumerLagVarianceRule]

    def validate(self, item: LegacyConsumerLagVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyConsumerLagVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConsumerLagVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_consumer_lag_variance_validator() -> LegacyConsumerLagVarianceValidator:
    return LegacyConsumerLagVarianceValidator(
        rules=[LegacyConsumerLagVarianceRequiredUnitRule(message="legacy consumer lag variance needs a value"), LegacyConsumerLagVarianceCodePrefixRule(prefix="X"), LegacyConsumerLagVarianceDriftRangeRule(min=7.9, max=1564.8), LegacyConsumerLagVarianceBytesScannedRangeRule(min=16, max=255), LegacyConsumerLagVarianceCodeLengthRule(max_length=16)],
    )


class LegacyConsumerLagVarianceAdjuster(Protocol):
    """One step of the legacy consumer lag variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyConsumerLagVariance, value: float) -> float: ...


@dataclass
class RoundingLegacyConsumerLagVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyConsumerLagVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLegacyConsumerLagVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyConsumerLagVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitLegacyConsumerLagVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: LegacyConsumerLagVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLegacyConsumerLagVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyConsumerLagVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyConsumerLagVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyConsumerLagVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyConsumerLagVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyConsumerLagVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyConsumerLagVarianceEngine:
    """Runs the legacy consumer lag variance steps in order and keeps a trace of each."""

    steps: list[LegacyConsumerLagVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyConsumerLagVariance) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyConsumerLagVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_consumer_lag_variance_engine(flags: Registry) -> LegacyConsumerLagVarianceEngine:
    return LegacyConsumerLagVarianceEngine(
        steps=[RoundingLegacyConsumerLagVarianceAdjuster(step=0.05), CapLegacyConsumerLagVarianceAdjuster(cap=11099.0), UnitLegacyConsumerLagVarianceAdjuster(factors={"east": 1.19}), MinimumLegacyConsumerLagVarianceAdjuster(minimum=35.4), FlaggedLegacyConsumerLagVarianceAdjuster(flags=flags, flag="legacy-consumer-lag-variance-weighted", percent=9.0), TieredLegacyConsumerLagVarianceAdjuster(bounds=[365.0, 1881.0, 4694.0, 5234.0], rates=[0.99, 0.87, 0.82, 1.0])],
        trace=[],
        floor=4.3,
        ceiling=50568.8,
    )


@dataclass
class LegacyConsumerLagVarianceView:
    """How screens and exports show a legacy consumer lag variance."""

    code: str
    title: str
    freshness_hours: str
    drift: str
    bytes_scanned: str
    unit: str
    region: str
    grace_days: str
    status_label: str


def to_legacy_consumer_lag_variance_view(item: LegacyConsumerLagVariance) -> LegacyConsumerLagVarianceView:
    return LegacyConsumerLagVarianceView(
        code=truncate(item.code, 64),
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        drift=format(item.drift, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        unit=item.unit,
        region=item.region,
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_consumer_lag_variance_views(
    items: list[LegacyConsumerLagVariance],
) -> list[LegacyConsumerLagVarianceView]:
    views: list[LegacyConsumerLagVarianceView] = []
    for item in items:
        views.append(to_legacy_consumer_lag_variance_view(item))
    return views


def sum_legacy_consumer_lag_variance_view(view: LegacyConsumerLagVarianceView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_drift = float(view.drift)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_freshness_hours) + parsed_drift + float(parsed_bytes_scanned)


def merge_legacy_consumer_lag_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_consumer_lag_variance_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_topic_checkpoints_for_variance(items: list[TopicCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_legacy_consumer_lag_variances_from_checkpoint(
    items: list[TopicCheckpoint],
) -> list[LegacyConsumerLagVariance]:
    out: list[LegacyConsumerLagVariance] = []
    for item in items:
        derived = new_legacy_consumer_lag_variance(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def apply_legacy_consumer_lag_variance(item: LegacyConsumerLagVariance) -> str:
    return classify_topic_checkpoint(item.net_volume())
