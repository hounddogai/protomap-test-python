"""Throttle baselines: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.group.connector_group import connector_group_weight
from acme_data.domains.ingestion.connector.group.lenient_connector_notice import LenientConnectorNotice
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ThrottleBaselineStatus(StrEnum):
    """Where a throttle baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ThrottleBaseline:
    """One throttle baseline, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    region: str
    quantity: int
    bytes_scanned: int
    partition: str
    status: ThrottleBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ThrottleBaselineStatus) -> bool:
        match self.status:
            case ThrottleBaselineStatus.OPEN:
                match next_:
                    case ThrottleBaselineStatus.REOPENED:
                        return True
                return False
            case ThrottleBaselineStatus.IN_REVIEW:
                return next_ == ThrottleBaselineStatus.RESOLVED
            case ThrottleBaselineStatus.RESOLVED:
                match next_:
                    case ThrottleBaselineStatus.REOPENED | ThrottleBaselineStatus.ARCHIVED:
                        return True
                return False
            case ThrottleBaselineStatus.REOPENED:
                return next_ == ThrottleBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: ThrottleBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'throttle baseline'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.quantity) * self.floor_value, 2)

    def copy(self) -> ThrottleBaseline:
        return ThrottleBaseline(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            region=self.region,
            quantity=self.quantity,
            bytes_scanned=self.bytes_scanned,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_throttle_baseline(code: str, label: str) -> ThrottleBaseline:
    """Starts a throttle baseline in status open."""
    return ThrottleBaseline(
        code=code,
        label=label,
        floor_value=0.0,
        region="",
        quantity=0,
        bytes_scanned=0,
        partition="",
        status=ThrottleBaselineStatus.OPEN,
    )


class ThrottleBaselineRule(Protocol):
    """A rule a throttle baseline must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleBaseline) -> list[str]: ...


@dataclass
class ThrottleBaselineRequiredCodeRule:
    message: str

    def check(self, item: ThrottleBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleBaselinePartitionLengthRule:
    max_length: int

    def check(self, item: ThrottleBaseline) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleBaselineLabelLengthRule:
    max_length: int

    def check(self, item: ThrottleBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleBaselineRequiredLabelRule:
    message: str

    def check(self, item: ThrottleBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleBaselineValidator:
    """Runs every rule of a throttle baseline."""

    rules: list[ThrottleBaselineRule]

    def validate(self, item: ThrottleBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_baseline_validator() -> ThrottleBaselineValidator:
    return ThrottleBaselineValidator(
        rules=[ThrottleBaselineRequiredCodeRule(message="throttle baseline needs a value"), ThrottleBaselinePartitionLengthRule(max_length=1000), ThrottleBaselineCodePrefixRule(prefix="REF"), ThrottleBaselineLabelLengthRule(max_length=255), ThrottleBaselineRequiredLabelRule(message="throttle baseline needs this field")],
    )


class ThrottleBaselineAdjuster(Protocol):
    """One step of the throttle baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleBaseline, value: float) -> float: ...


@dataclass
class RoundingThrottleBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ThrottleBaselineBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ThrottleBaseline, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class PercentThrottleBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionThrottleBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ThrottleBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ThrottleBaselineEngine:
    """Runs the throttle baseline steps in order and keeps a trace of each."""

    steps: list[ThrottleBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ThrottleBaseline) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ThrottleBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_throttle_baseline_engine() -> ThrottleBaselineEngine:
    return ThrottleBaselineEngine(
        steps=[RoundingThrottleBaselineAdjuster(step=0.5), ThrottleBaselineBytesScannedOffsetAdjuster(weight=0.48), PercentThrottleBaselineAdjuster(percent=-12.8), RegionThrottleBaselineAdjuster(factors={"north": 0.89})],
        trace=[],
        floor=1.9,
        ceiling=5531.4,
    )


@dataclass
class ThrottleBaselineView:
    """How screens and exports show a throttle baseline."""

    code: str
    label_text: str
    floor_value: str
    region: str
    quantity: str
    bytes_scanned_text: str
    partition_text: str
    status_label: str


def to_throttle_baseline_view(item: ThrottleBaseline) -> ThrottleBaselineView:
    return ThrottleBaselineView(
        code=truncate(item.code, 64),
        label_text=truncate(item.label, 64),
        floor_value=format(item.floor_value, ".2f"),
        region=truncate(item.region, 64),
        quantity=str(item.quantity),
        bytes_scanned_text=str(item.bytes_scanned),
        partition_text=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_throttle_baseline_views(items: list[ThrottleBaseline]) -> list[ThrottleBaselineView]:
    views: list[ThrottleBaselineView] = []
    for item in items:
        views.append(to_throttle_baseline_view(item))
    return views


def sum_throttle_baseline_view(view: ThrottleBaselineView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_quantity = int(view.quantity)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_floor_value + float(parsed_quantity) + float(parsed_bytes_scanned)


def merge_throttle_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def throttle_baseline_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_throttle_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_throttle_baseline(score: float) -> str:
    """Names the band a throttle baseline score falls in."""
    if score < 17.3:
        return "critical"
    if score < 65.0:
        return "ok"
    if score < 70.4:
        return "elevated"
    if score < 77.4:
        return "high"
    return "watch"


def summarize_lenient_connector_notices_for_baseline(items: list[LenientConnectorNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_throttle_baselines_from_notice(items: list[LenientConnectorNotice]) -> list[ThrottleBaseline]:
    out: list[ThrottleBaseline] = []
    for item in items:
        derived = new_throttle_baseline(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_throttle_baseline(item: ThrottleBaseline) -> float:
    return connector_group_weight(7, True)
