"""Lenient dimension notices: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_baseline.regional_join_path_baseline import RegionalJoinPathBaseline
from acme_data.domains.semantic.join_path.path_baseline.scheduled_join_path_profile import (
    normalize_scheduled_join_path_profile_code,
)
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LenientDimensionNoticeStatus(StrEnum):
    """Where a lenient dimension notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientDimensionNotice:
    """One lenient dimension notice, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    partition: str
    summary: str
    limit: int
    rate: float
    archived: bool
    status: LenientDimensionNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDimensionNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientDimensionNoticeStatus) -> bool:
        match self.status:
            case LenientDimensionNoticeStatus.NEW:
                return next_ == LenientDimensionNoticeStatus.QUEUED or next_ == LenientDimensionNoticeStatus.FAILED
            case LenientDimensionNoticeStatus.QUEUED:
                return next_ == LenientDimensionNoticeStatus.RUNNING or next_ == LenientDimensionNoticeStatus.FAILED
            case LenientDimensionNoticeStatus.RUNNING:
                match next_:
                    case LenientDimensionNoticeStatus.DONE | LenientDimensionNoticeStatus.FAILED:
                        return True
                return False
            case LenientDimensionNoticeStatus.DONE:
                match next_:
                    case LenientDimensionNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDimensionNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient dimension notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(self.score + float(self.limit), 2)

    def copy(self) -> LenientDimensionNotice:
        return LenientDimensionNotice(
            code=self.code,
            title=self.title,
            score=self.score,
            partition=self.partition,
            summary=self.summary,
            limit=self.limit,
            rate=self.rate,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_dimension_notice(code: str, title: str) -> LenientDimensionNotice:
    """Starts a lenient dimension notice in status new."""
    return LenientDimensionNotice(
        code=code,
        title=title,
        score=0.0,
        partition="",
        summary="",
        limit=0,
        rate=0.0,
        archived=False,
        status=LenientDimensionNoticeStatus.NEW,
    )


class LenientDimensionNoticeRule(Protocol):
    """A rule a lenient dimension notice must pass. Check returns its problems, or none."""

    def check(self, item: LenientDimensionNotice) -> list[str]: ...


@dataclass
class LenientDimensionNoticePartitionLengthRule:
    max_length: int

    def check(self, item: LenientDimensionNotice) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDimensionNoticeRequiredTitleRule:
    message: str

    def check(self, item: LenientDimensionNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDimensionNoticeCodeLengthRule:
    max_length: int

    def check(self, item: LenientDimensionNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDimensionNoticeRateRangeRule:
    min: float
    max: float

    def check(self, item: LenientDimensionNotice) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientDimensionNoticeTitleLengthRule:
    max_length: int

    def check(self, item: LenientDimensionNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDimensionNoticeValidator:
    """Runs every rule of a lenient dimension notice."""

    rules: list[LenientDimensionNoticeRule]

    def validate(self, item: LenientDimensionNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientDimensionNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDimensionNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_dimension_notice_validator() -> LenientDimensionNoticeValidator:
    return LenientDimensionNoticeValidator(
        rules=[LenientDimensionNoticePartitionLengthRule(max_length=3600), LenientDimensionNoticeRequiredTitleRule(message="lenient dimension notice needs a value"), LenientDimensionNoticeCodeLengthRule(max_length=16), LenientDimensionNoticeRateRangeRule(min=5.5, max=4027.7), LenientDimensionNoticeTitleLengthRule(max_length=16)],
    )


class LenientDimensionNoticeStep(Protocol):
    """One step of the lenient dimension notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientDimensionNotice, value: float) -> float: ...


@dataclass
class TieredLenientDimensionNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientDimensionNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLenientDimensionNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientDimensionNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientDimensionNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientDimensionNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientDimensionNoticeEngine:
    """Runs the lenient dimension notice steps in order and keeps a trace of each."""

    steps: list[LenientDimensionNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientDimensionNotice) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientDimensionNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_dimension_notice_engine() -> LenientDimensionNoticeEngine:
    return LenientDimensionNoticeEngine(
        steps=[TieredLenientDimensionNoticeAdjuster(bounds=[1553.0, 8960.0, 9132.0], rates=[0.9, 1.0, 0.97]), RoundingLenientDimensionNoticeAdjuster(step=5.0), MinimumLenientDimensionNoticeAdjuster(minimum=22.2)],
        trace=[],
        floor=3.4,
        ceiling=51649.8,
    )


def lenient_dimension_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_dimension_notice(score: float) -> str:
    """Names the band a lenient dimension notice score falls in."""
    if score < 20.2:
        return "critical"
    if score < 74.7:
        return "low"
    return "high"


def lenient_dimension_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_regional_join_path_baselines_for_notice(items: list[RegionalJoinPathBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_lenient_dimension_notices_from_baseline(
    items: list[RegionalJoinPathBaseline],
) -> list[LenientDimensionNotice]:
    out: list[LenientDimensionNotice] = []
    for item in items:
        derived = new_lenient_dimension_notice(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_lenient_dimension_notice(item: LenientDimensionNotice) -> str:
    return normalize_scheduled_join_path_profile_code(item.code)
