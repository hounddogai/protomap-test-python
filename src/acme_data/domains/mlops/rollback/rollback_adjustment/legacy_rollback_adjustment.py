"""Legacy rollback adjustments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class LegacyRollbackAdjustmentStatus(StrEnum):
    """Where a legacy rollback adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyRollbackAdjustment:
    """A legacy rollback adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    updated_at: int
    ratio: float
    score: float
    status: LegacyRollbackAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyRollbackAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyRollbackAdjustmentStatus) -> bool:
        match self.status:
            case LegacyRollbackAdjustmentStatus.DRAFT:
                return next_ == LegacyRollbackAdjustmentStatus.SUSPENDED or next_ == LegacyRollbackAdjustmentStatus.CLOSED
            case LegacyRollbackAdjustmentStatus.PENDING:
                match next_:
                    case LegacyRollbackAdjustmentStatus.SUSPENDED:
                        return True
                return False
            case LegacyRollbackAdjustmentStatus.ACTIVE:
                return next_ == LegacyRollbackAdjustmentStatus.SUSPENDED or next_ == LegacyRollbackAdjustmentStatus.CLOSED
            case LegacyRollbackAdjustmentStatus.SUSPENDED:
                return next_ == LegacyRollbackAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: LegacyRollbackAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy rollback adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy rollback adjustment'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.updated_at) + self.score, 2)

    def copy(self) -> LegacyRollbackAdjustment:
        return LegacyRollbackAdjustment(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            ratio=self.ratio,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_rollback_adjustment(code: str, title: str) -> LegacyRollbackAdjustment:
    """Starts a legacy rollback adjustment in status draft."""
    return LegacyRollbackAdjustment(
        code=code,
        title=title,
        updated_at=0,
        ratio=0.0,
        score=0.0,
        status=LegacyRollbackAdjustmentStatus.DRAFT,
    )


class LegacyRollbackAdjustmentRule(Protocol):
    """A rule a legacy rollback adjustment must pass. Check returns its problems, or none."""

    def check(self, item: LegacyRollbackAdjustment) -> list[str]: ...


@dataclass
class LegacyRollbackAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: LegacyRollbackAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyRollbackAdjustmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: LegacyRollbackAdjustment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyRollbackAdjustmentUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyRollbackAdjustment) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyRollbackAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: LegacyRollbackAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRollbackAdjustmentValidator:
    """Runs every rule of a legacy rollback adjustment."""

    rules: list[LegacyRollbackAdjustmentRule]

    def validate(self, item: LegacyRollbackAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyRollbackAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyRollbackAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_rollback_adjustment_validator() -> LegacyRollbackAdjustmentValidator:
    return LegacyRollbackAdjustmentValidator(
        rules=[LegacyRollbackAdjustmentRequiredCodeRule(message="legacy rollback adjustment needs this field"), LegacyRollbackAdjustmentScoreRangeRule(min=5.8, max=1702.6), LegacyRollbackAdjustmentUpdatedAtRangeRule(min=16, max=255), LegacyRollbackAdjustmentCodeLengthRule(max_length=80)],
    )


class LegacyRollbackAdjustmentStep(Protocol):
    """One step of the legacy rollback adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyRollbackAdjustment, value: float) -> float: ...


@dataclass
class PercentLegacyRollbackAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyRollbackAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyRollbackAdjustmentScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: LegacyRollbackAdjustment, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedLegacyRollbackAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyRollbackAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLegacyRollbackAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyRollbackAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyRollbackAdjustmentEngine:
    """Runs the legacy rollback adjustment steps in order and keeps a trace of each."""

    steps: list[LegacyRollbackAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyRollbackAdjustment) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyRollbackAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_rollback_adjustment_engine(flags: Registry) -> LegacyRollbackAdjustmentEngine:
    return LegacyRollbackAdjustmentEngine(
        steps=[PercentLegacyRollbackAdjustmentAdjuster(percent=-23.5), LegacyRollbackAdjustmentScoreOffsetAdjuster(weight=0.22), FlaggedLegacyRollbackAdjustmentAdjuster(flags=flags, flag="legacy-rollback-adjustment-legacy", percent=-0.1), MinimumLegacyRollbackAdjustmentAdjuster(minimum=5.8)],
        trace=[],
        floor=3.1,
        ceiling=2640.7,
    )


@dataclass
class LegacyRollbackAdjustmentView:
    """How screens and exports show a legacy rollback adjustment."""

    code: str
    title: str
    updated_at: str
    ratio_text: str
    score_text: str
    status_label: str


def to_legacy_rollback_adjustment_view(item: LegacyRollbackAdjustment) -> LegacyRollbackAdjustmentView:
    return LegacyRollbackAdjustmentView(
        code=item.code,
        title=item.title,
        updated_at=str(item.updated_at),
        ratio_text=format(item.ratio, ".2f"),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_rollback_adjustment_views(
    items: list[LegacyRollbackAdjustment],
) -> list[LegacyRollbackAdjustmentView]:
    views: list[LegacyRollbackAdjustmentView] = []
    for item in items:
        views.append(to_legacy_rollback_adjustment_view(item))
    return views


def sum_legacy_rollback_adjustment_view(view: LegacyRollbackAdjustmentView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_ratio = float(view.ratio_text)
    parsed_score = float(view.score_text)
    return float(parsed_updated_at) + parsed_ratio + parsed_score


def merge_legacy_rollback_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_rollback_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_legacy_rollback_adjustment_code(code: str) -> str:
    """Puts a legacy rollback adjustment code in its canonical LRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LRA-"):
        return clean
    return f"LRA-{clean.replace(' ', '-')}"


def legacy_rollback_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
