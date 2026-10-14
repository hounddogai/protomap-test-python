"""Consumer lag mappings: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.exception.seasonal_consumer_lag_metric import (
    seasonal_consumer_lag_metric_bucket,
)
from acme_data.domains.streaming.consumer_lag.exception.weighted_consumer_lag_batch import WeightedConsumerLagBatch
from acme_data.domains.streaming.topic.topic_audit.lenient_topic_agreement import lenient_topic_agreement_weight
from acme_data.domains.streaming.topic.topic_audit.weighted_topic_audit import WeightedTopicAudit
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ConsumerLagMappingStatus(StrEnum):
    """Where a consumer lag mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConsumerLagMapping:
    """The record of a consumer lag mapping and its current status."""

    code: str
    name: str
    owner_team: str
    dataset_id: str
    window_days: int
    created_at: int
    region: str
    null_ratio: float
    status: ConsumerLagMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagMappingStatus) -> bool:
        match self.status:
            case ConsumerLagMappingStatus.CREATED:
                match next_:
                    case ConsumerLagMappingStatus.PUBLISHED | ConsumerLagMappingStatus.RETIRED:
                        return True
                return False
            case ConsumerLagMappingStatus.VALIDATED:
                match next_:
                    case ConsumerLagMappingStatus.PUBLISHED | ConsumerLagMappingStatus.RETIRED:
                        return True
                return False
            case ConsumerLagMappingStatus.PUBLISHED:
                match next_:
                    case ConsumerLagMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(self.null_ratio - float(self.window_days), 2)

    def copy(self) -> ConsumerLagMapping:
        return ConsumerLagMapping(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            created_at=self.created_at,
            region=self.region,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_consumer_lag_mapping(code: str, name: str) -> ConsumerLagMapping:
    """Starts a consumer lag mapping in status created."""
    return ConsumerLagMapping(
        code=code,
        name=name,
        owner_team="",
        dataset_id="",
        window_days=0,
        created_at=0,
        region="",
        null_ratio=0.0,
        status=ConsumerLagMappingStatus.CREATED,
    )


class ConsumerLagMappingRule(Protocol):
    """A rule a consumer lag mapping must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagMapping) -> list[str]: ...


@dataclass
class ConsumerLagMappingRequiredOwnerTeamRule:
    message: str

    def check(self, item: ConsumerLagMapping) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsumerLagMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class ConsumerLagMappingRequiredNameRule:
    message: str

    def check(self, item: ConsumerLagMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagMappingOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ConsumerLagMapping) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagMappingValidator:
    """Runs every rule of a consumer lag mapping."""

    rules: list[ConsumerLagMappingRule]

    def validate(self, item: ConsumerLagMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_mapping_validator() -> ConsumerLagMappingValidator:
    return ConsumerLagMappingValidator(
        rules=[ConsumerLagMappingRequiredOwnerTeamRule(message="consumer lag mapping needs an entry"), ConsumerLagMappingAllowedCodeRule(allowed=["pending", "strict", "seasonal"]), ConsumerLagMappingRequiredNameRule(message="consumer lag mapping needs a value"), ConsumerLagMappingOwnerTeamLengthRule(max_length=80)],
    )


class ConsumerLagMappingAdjuster(Protocol):
    """One step of the consumer lag mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagMapping, value: float) -> float: ...


@dataclass
class FlaggedConsumerLagMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagMappingCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ConsumerLagMapping, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingConsumerLagMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredConsumerLagMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsumerLagMappingEngine:
    """Runs the consumer lag mapping steps in order and keeps a trace of each."""

    steps: list[ConsumerLagMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsumerLagMapping) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consumer_lag_mapping_engine(flags: Registry) -> ConsumerLagMappingEngine:
    return ConsumerLagMappingEngine(
        steps=[FlaggedConsumerLagMappingAdjuster(flags=flags, flag="consumer-lag-mapping-rolling", percent=9.9), ConsumerLagMappingCreatedAtOffsetAdjuster(weight=0.98), RoundingConsumerLagMappingAdjuster(step=0.25), TieredConsumerLagMappingAdjuster(bounds=[1364.0, 5183.0, 5512.0, 6719.0], rates=[0.83, 0.83, 0.85, 0.93])],
        trace=[],
        floor=1.4,
        ceiling=63896.5,
    )


def merge_consumer_lag_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_consumer_lag_mapping(score: float) -> str:
    """Names the band a consumer lag mapping score falls in."""
    if score < 76.5:
        return "ok"
    if score < 93.5:
        return "medium"
    return "low"


def consumer_lag_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def consumer_lag_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_topic_audits_for_mapping(items: list[WeightedTopicAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_consumer_lag_mappings_from_audit(items: list[WeightedTopicAudit]) -> list[ConsumerLagMapping]:
    out: list[ConsumerLagMapping] = []
    for item in items:
        derived = new_consumer_lag_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_consumer_lag_mapping(item: ConsumerLagMapping) -> float:
    return lenient_topic_agreement_weight(6, True)


def summarize_weighted_consumer_lag_batches_for_mapping(items: list[WeightedConsumerLagBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_consumer_lag_mappings_from_batch(items: list[WeightedConsumerLagBatch]) -> list[ConsumerLagMapping]:
    out: list[ConsumerLagMapping] = []
    for item in items:
        derived = new_consumer_lag_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_consumer_lag_mapping(item: ConsumerLagMapping) -> str:
    return seasonal_consumer_lag_metric_bucket(item.effective_value())
