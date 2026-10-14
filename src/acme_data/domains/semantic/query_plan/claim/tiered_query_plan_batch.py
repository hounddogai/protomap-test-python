"""Tiered query plan batches: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TieredQueryPlanBatchStatus(StrEnum):
    """Where a tiered query plan batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredQueryPlanBatch:
    """The record of a tiered query plan batch and its current status."""

    code: str
    label: str
    contact_email: str
    country: str
    archived: bool
    minimum: float
    title: str
    weight: float
    watermark: int
    source: str
    status: TieredQueryPlanBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryPlanBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredQueryPlanBatchStatus) -> bool:
        match self.status:
            case TieredQueryPlanBatchStatus.PROPOSED:
                return next_ == TieredQueryPlanBatchStatus.REJECTED
            case TieredQueryPlanBatchStatus.APPROVED:
                match next_:
                    case TieredQueryPlanBatchStatus.REJECTED | TieredQueryPlanBatchStatus.WITHDRAWN:
                        return True
                return False
            case TieredQueryPlanBatchStatus.REJECTED:
                return next_ == TieredQueryPlanBatchStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredQueryPlanBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query plan batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_value(self) -> float:
        return round(float(self.watermark) * self.weight, 2)

    def copy(self) -> TieredQueryPlanBatch:
        return TieredQueryPlanBatch(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            country=self.country,
            archived=self.archived,
            minimum=self.minimum,
            title=self.title,
            weight=self.weight,
            watermark=self.watermark,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_query_plan_batch(code: str, label: str) -> TieredQueryPlanBatch:
    """Starts a tiered query plan batch in status proposed."""
    return TieredQueryPlanBatch(
        code=code,
        label=label,
        contact_email="",
        country="",
        archived=False,
        minimum=0.0,
        title="",
        weight=0.0,
        watermark=0,
        source="",
        status=TieredQueryPlanBatchStatus.PROPOSED,
    )


class TieredQueryPlanBatchRule(Protocol):
    """A rule a tiered query plan batch must pass. Check returns its problems, or none."""

    def check(self, item: TieredQueryPlanBatch) -> list[str]: ...


@dataclass
class TieredQueryPlanBatchCodeLengthRule:
    max_length: int

    def check(self, item: TieredQueryPlanBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryPlanBatchRequiredCountryRule:
    message: str

    def check(self, item: TieredQueryPlanBatch) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryPlanBatchRequiredLabelRule:
    message: str

    def check(self, item: TieredQueryPlanBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryPlanBatchArchivedGuardRule:
    limit: float

    def check(self, item: TieredQueryPlanBatch) -> list[str]:
        if item.archived and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while archived"]
        return []


@dataclass
class TieredQueryPlanBatchValidator:
    """Runs every rule of a tiered query plan batch."""

    rules: list[TieredQueryPlanBatchRule]

    def validate(self, item: TieredQueryPlanBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredQueryPlanBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQueryPlanBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_query_plan_batch_validator() -> TieredQueryPlanBatchValidator:
    return TieredQueryPlanBatchValidator(
        rules=[TieredQueryPlanBatchCodeLengthRule(max_length=16), TieredQueryPlanBatchRequiredCountryRule(message="tiered query plan batch needs this field"), TieredQueryPlanBatchRequiredLabelRule(message="tiered query plan batch needs an entry"), TieredQueryPlanBatchArchivedGuardRule(limit=4.5)],
    )


class TieredQueryPlanBatchAdjuster(Protocol):
    """One step of the tiered query plan batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredQueryPlanBatch, value: float) -> float: ...


@dataclass
class CapTieredQueryPlanBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredQueryPlanBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredQueryPlanBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredQueryPlanBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryTieredQueryPlanBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: TieredQueryPlanBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTieredQueryPlanBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredQueryPlanBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredQueryPlanBatchEngine:
    """Runs the tiered query plan batch steps in order and keeps a trace of each."""

    steps: list[TieredQueryPlanBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredQueryPlanBatch) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredQueryPlanBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_query_plan_batch_engine() -> TieredQueryPlanBatchEngine:
    return TieredQueryPlanBatchEngine(
        steps=[CapTieredQueryPlanBatchAdjuster(cap=28541.0), PercentTieredQueryPlanBatchAdjuster(percent=6.7), CountryTieredQueryPlanBatchAdjuster(factors={"south": 0.91}), TieredTieredQueryPlanBatchAdjuster(bounds=[3054.0, 3335.0, 6080.0], rates=[0.96, 1.19, 1.0])],
        trace=[],
        floor=1.8,
        ceiling=85452.7,
    )


def classify_tiered_query_plan_batch(score: float) -> str:
    """Names the band a tiered query plan batch score falls in."""
    if score < 47.6:
        return "elevated"
    if score < 60.5:
        return "low"
    return "medium"


def tiered_query_plan_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_tiered_query_plan_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
