"""Tiered variant adjustments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredVariantAdjustmentStatus(StrEnum):
    """Where a tiered variant adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredVariantAdjustment:
    """One tiered variant adjustment, with what the planners need to act on it."""

    code: str
    title: str
    ratio: float
    floor_value: float
    starts_at: int
    locale: str
    channel: str
    status: TieredVariantAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredVariantAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredVariantAdjustmentStatus) -> bool:
        match self.status:
            case TieredVariantAdjustmentStatus.OPEN:
                return next_ == TieredVariantAdjustmentStatus.RESOLVED
            case TieredVariantAdjustmentStatus.IN_REVIEW:
                return next_ == TieredVariantAdjustmentStatus.RESOLVED or next_ == TieredVariantAdjustmentStatus.ARCHIVED
            case TieredVariantAdjustmentStatus.RESOLVED:
                match next_:
                    case TieredVariantAdjustmentStatus.REOPENED | TieredVariantAdjustmentStatus.ARCHIVED:
                        return True
                return False
            case TieredVariantAdjustmentStatus.REOPENED:
                return next_ == TieredVariantAdjustmentStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredVariantAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered variant adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered variant adjustment'} {self.code}"

    def projected_total(self) -> float:
        return round(self.ratio + self.floor_value, 2)

    def copy(self) -> TieredVariantAdjustment:
        return TieredVariantAdjustment(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            floor_value=self.floor_value,
            starts_at=self.starts_at,
            locale=self.locale,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_variant_adjustment(code: str, title: str) -> TieredVariantAdjustment:
    """Starts a tiered variant adjustment in status open."""
    return TieredVariantAdjustment(
        code=code,
        title=title,
        ratio=0.0,
        floor_value=0.0,
        starts_at=0,
        locale="",
        channel="",
        status=TieredVariantAdjustmentStatus.OPEN,
    )


class TieredVariantAdjustmentRule(Protocol):
    """A rule a tiered variant adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TieredVariantAdjustment) -> list[str]: ...


@dataclass
class TieredVariantAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: TieredVariantAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredVariantAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: TieredVariantAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredVariantAdjustmentAllowedChannelRule:
    allowed: list[str]

    def check(self, item: TieredVariantAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is inconsistent"]
        return []


@dataclass
class TieredVariantAdjustmentChannelLengthRule:
    max_length: int

    def check(self, item: TieredVariantAdjustment) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredVariantAdjustmentValidator:
    """Runs every rule of a tiered variant adjustment."""

    rules: list[TieredVariantAdjustmentRule]

    def validate(self, item: TieredVariantAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredVariantAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredVariantAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_variant_adjustment_validator() -> TieredVariantAdjustmentValidator:
    return TieredVariantAdjustmentValidator(
        rules=[TieredVariantAdjustmentTitleLengthRule(max_length=1000), TieredVariantAdjustmentCodePrefixRule(prefix="OPS"), TieredVariantAdjustmentAllowedChannelRule(allowed=["default"]), TieredVariantAdjustmentChannelLengthRule(max_length=3600)],
    )


class TieredVariantAdjustmentFactor(Protocol):
    """One step of the tiered variant adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredVariantAdjustment, value: float) -> float: ...


@dataclass
class PercentTieredVariantAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredVariantAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredVariantAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredVariantAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTieredVariantAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredVariantAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredVariantAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredVariantAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredVariantAdjustmentEngine:
    """Runs the tiered variant adjustment steps in order and keeps a trace of each."""

    steps: list[TieredVariantAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredVariantAdjustment) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[TieredVariantAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_variant_adjustment_engine(flags: Registry) -> TieredVariantAdjustmentEngine:
    return TieredVariantAdjustmentEngine(
        steps=[PercentTieredVariantAdjustmentAdjuster(percent=18.1), MinimumTieredVariantAdjustmentAdjuster(minimum=9.0), FlaggedTieredVariantAdjustmentAdjuster(flags=flags, flag="tiered-variant-adjustment-seasonal", percent=0.3), RoundingTieredVariantAdjustmentAdjuster(step=0.1)],
        trace=[],
        floor=0.7,
        ceiling=54949.1,
    )


@dataclass
class TieredVariantAdjustmentView:
    """How screens and exports show a tiered variant adjustment."""

    code_text: str
    title: str
    ratio: str
    floor_value: str
    starts_at_text: str
    locale_text: str
    channel: str
    status_label: str


def to_tiered_variant_adjustment_view(item: TieredVariantAdjustment) -> TieredVariantAdjustmentView:
    return TieredVariantAdjustmentView(
        code_text=item.code,
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        starts_at_text=str(item.starts_at),
        locale_text=truncate(item.locale, 120),
        channel=truncate(item.channel, 40),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_variant_adjustment_views(items: list[TieredVariantAdjustment]) -> list[TieredVariantAdjustmentView]:
    views: list[TieredVariantAdjustmentView] = []
    for item in items:
        views.append(to_tiered_variant_adjustment_view(item))
    return views


def sum_tiered_variant_adjustment_view(view: TieredVariantAdjustmentView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_floor_value = float(view.floor_value)
    parsed_starts_at = int(view.starts_at_text)
    return parsed_ratio + parsed_floor_value + float(parsed_starts_at)


def classify_tiered_variant_adjustment(score: float) -> str:
    """Names the band a tiered variant adjustment score falls in."""
    if score < 28.1:
        return "watch"
    if score < 36.7:
        return "critical"
    if score < 95.7:
        return "minimal"
    return "low"


def normalize_tiered_variant_adjustment_code(code: str) -> str:
    """Puts a tiered variant adjustment code in its canonical TVA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TVA-"):
        return clean
    return f"TVA-{clean.replace(' ', '-')}"
