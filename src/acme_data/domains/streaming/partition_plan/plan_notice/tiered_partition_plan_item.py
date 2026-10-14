"""Tiered partition plan items: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.rollup.rolling_topic_entry import classify_rolling_topic_entry
from acme_data.domains.streaming.topic.rollup.scheduled_topic_segment import ScheduledTopicSegment
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredPartitionPlanItemStatus(StrEnum):
    """Where a tiered partition plan item is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredPartitionPlanItem:
    """One tiered partition plan item, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    external_ref: str
    schema_version: int
    minimum: float
    status: TieredPartitionPlanItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredPartitionPlanItemStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredPartitionPlanItemStatus) -> bool:
        match self.status:
            case TieredPartitionPlanItemStatus.REQUESTED:
                return next_ == TieredPartitionPlanItemStatus.GRANTED or next_ == TieredPartitionPlanItemStatus.REVOKED
            case TieredPartitionPlanItemStatus.GRANTED:
                match next_:
                    case TieredPartitionPlanItemStatus.EXPIRED:
                        return True
                return False
            case TieredPartitionPlanItemStatus.REVOKED:
                match next_:
                    case TieredPartitionPlanItemStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredPartitionPlanItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered partition plan item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(self.minimum - float(self.retries), 2)

    def copy(self) -> TieredPartitionPlanItem:
        return TieredPartitionPlanItem(
            code=self.code,
            name=self.name,
            retries=self.retries,
            external_ref=self.external_ref,
            schema_version=self.schema_version,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_partition_plan_item(code: str, name: str) -> TieredPartitionPlanItem:
    """Starts a tiered partition plan item in status requested."""
    return TieredPartitionPlanItem(
        code=code,
        name=name,
        retries=0,
        external_ref="",
        schema_version=0,
        minimum=0.0,
        status=TieredPartitionPlanItemStatus.REQUESTED,
    )


class TieredPartitionPlanItemRule(Protocol):
    """A rule a tiered partition plan item must pass. Check returns its problems, or none."""

    def check(self, item: TieredPartitionPlanItem) -> list[str]: ...


@dataclass
class TieredPartitionPlanItemRequiredCodeRule:
    message: str

    def check(self, item: TieredPartitionPlanItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredPartitionPlanItemNameLengthRule:
    max_length: int

    def check(self, item: TieredPartitionPlanItem) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPartitionPlanItemCodePrefixRule:
    prefix: str

    def check(self, item: TieredPartitionPlanItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredPartitionPlanItemRequiredExternalRefRule:
    message: str

    def check(self, item: TieredPartitionPlanItem) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredPartitionPlanItemValidator:
    """Runs every rule of a tiered partition plan item."""

    rules: list[TieredPartitionPlanItemRule]

    def validate(self, item: TieredPartitionPlanItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredPartitionPlanItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredPartitionPlanItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_partition_plan_item_validator() -> TieredPartitionPlanItemValidator:
    return TieredPartitionPlanItemValidator(
        rules=[TieredPartitionPlanItemRequiredCodeRule(message="tiered partition plan item needs a value"), TieredPartitionPlanItemNameLengthRule(max_length=120), TieredPartitionPlanItemCodePrefixRule(prefix="Q"), TieredPartitionPlanItemRequiredExternalRefRule(message="tiered partition plan item needs an entry")],
    )


class TieredPartitionPlanItemStep(Protocol):
    """One step of the tiered partition plan item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredPartitionPlanItem, value: float) -> float: ...


@dataclass
class TieredTieredPartitionPlanItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredPartitionPlanItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredPartitionPlanItemRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: TieredPartitionPlanItem, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RoundingTieredPartitionPlanItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredPartitionPlanItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTieredPartitionPlanItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredPartitionPlanItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredPartitionPlanItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredPartitionPlanItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredPartitionPlanItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredPartitionPlanItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPartitionPlanItemEngine:
    """Runs the tiered partition plan item steps in order and keeps a trace of each."""

    steps: list[TieredPartitionPlanItemStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredPartitionPlanItem) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredPartitionPlanItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_partition_plan_item_engine() -> TieredPartitionPlanItemEngine:
    return TieredPartitionPlanItemEngine(
        steps=[TieredTieredPartitionPlanItemAdjuster(bounds=[4358.0, 6945.0], rates=[0.93, 1.0]), TieredPartitionPlanItemRetriesOffsetAdjuster(weight=1.37), RoundingTieredPartitionPlanItemAdjuster(step=0.05), CapTieredPartitionPlanItemAdjuster(cap=1272.0), PercentTieredPartitionPlanItemAdjuster(percent=-15.8), MinimumTieredPartitionPlanItemAdjuster(minimum=30.8)],
        trace=[],
        floor=3.3,
        ceiling=15873.1,
    )


@dataclass
class TieredPartitionPlanItemView:
    """How screens and exports show a tiered partition plan item."""

    code_text: str
    name: str
    retries: str
    external_ref_text: str
    schema_version: str
    minimum: str
    status_label: str


def to_tiered_partition_plan_item_view(item: TieredPartitionPlanItem) -> TieredPartitionPlanItemView:
    return TieredPartitionPlanItemView(
        code_text=item.code,
        name=item.name,
        retries=str(item.retries),
        external_ref_text=truncate(item.external_ref, 120),
        schema_version=str(item.schema_version),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_partition_plan_item_views(items: list[TieredPartitionPlanItem]) -> list[TieredPartitionPlanItemView]:
    views: list[TieredPartitionPlanItemView] = []
    for item in items:
        views.append(to_tiered_partition_plan_item_view(item))
    return views


def sum_tiered_partition_plan_item_view(view: TieredPartitionPlanItemView) -> float:
    parsed_retries = int(view.retries)
    parsed_schema_version = int(view.schema_version)
    parsed_minimum = float(view.minimum)
    return float(parsed_retries) + float(parsed_schema_version) + parsed_minimum


def tiered_partition_plan_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_partition_plan_item_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_tiered_partition_plan_item(score: float) -> str:
    """Names the band a tiered partition plan item score falls in."""
    if score < 24.2:
        return "minimal"
    if score < 37.3:
        return "watch"
    if score < 54.7:
        return "high"
    return "critical"


def probe_tiered_partition_plan_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-partition-plan-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_scheduled_topic_segments_for_item(items: list[ScheduledTopicSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_partition_plan_items_from_segment(
    items: list[ScheduledTopicSegment],
) -> list[TieredPartitionPlanItem]:
    out: list[TieredPartitionPlanItem] = []
    for item in items:
        derived = new_tiered_partition_plan_item(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_tiered_partition_plan_item(item: TieredPartitionPlanItem) -> str:
    return classify_rolling_topic_entry(item.effective_exposure())
