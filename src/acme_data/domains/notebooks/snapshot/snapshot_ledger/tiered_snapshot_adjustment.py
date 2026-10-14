"""Tiered snapshot adjustments: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.draft.snapshot_draft import SnapshotDraft, classify_snapshot_draft
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class TieredSnapshotAdjustmentStatus(StrEnum):
    """Where a tiered snapshot adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredSnapshotAdjustment:
    """A tiered snapshot adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    priority: int
    locale: str
    status: TieredSnapshotAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSnapshotAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredSnapshotAdjustmentStatus) -> bool:
        match self.status:
            case TieredSnapshotAdjustmentStatus.CREATED:
                return next_ == TieredSnapshotAdjustmentStatus.VALIDATED or next_ == TieredSnapshotAdjustmentStatus.RETIRED
            case TieredSnapshotAdjustmentStatus.VALIDATED:
                match next_:
                    case TieredSnapshotAdjustmentStatus.PUBLISHED | TieredSnapshotAdjustmentStatus.RETIRED:
                        return True
                return False
            case TieredSnapshotAdjustmentStatus.PUBLISHED:
                return next_ == TieredSnapshotAdjustmentStatus.RETIRED
        return False

    def move_to(self, next_: TieredSnapshotAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered snapshot adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_total(self) -> float:
        return round(float(self.priority) - self.rate, 2)

    def copy(self) -> TieredSnapshotAdjustment:
        return TieredSnapshotAdjustment(
            code=self.code,
            title=self.title,
            rate=self.rate,
            priority=self.priority,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_snapshot_adjustment(code: str, title: str) -> TieredSnapshotAdjustment:
    """Starts a tiered snapshot adjustment in status created."""
    return TieredSnapshotAdjustment(
        code=code,
        title=title,
        rate=0.0,
        priority=0,
        locale="",
        status=TieredSnapshotAdjustmentStatus.CREATED,
    )


class TieredSnapshotAdjustmentRule(Protocol):
    """A rule a tiered snapshot adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TieredSnapshotAdjustment) -> list[str]: ...


@dataclass
class TieredSnapshotAdjustmentRequiredLocaleRule:
    message: str

    def check(self, item: TieredSnapshotAdjustment) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSnapshotAdjustmentAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: TieredSnapshotAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is expired"]
        return []


@dataclass
class TieredSnapshotAdjustmentLocaleLengthRule:
    max_length: int

    def check(self, item: TieredSnapshotAdjustment) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSnapshotAdjustmentRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredSnapshotAdjustment) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSnapshotAdjustmentValidator:
    """Runs every rule of a tiered snapshot adjustment."""

    rules: list[TieredSnapshotAdjustmentRule]

    def validate(self, item: TieredSnapshotAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredSnapshotAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSnapshotAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_snapshot_adjustment_validator() -> TieredSnapshotAdjustmentValidator:
    return TieredSnapshotAdjustmentValidator(
        rules=[TieredSnapshotAdjustmentRequiredLocaleRule(message="tiered snapshot adjustment needs a value"), TieredSnapshotAdjustmentAllowedLocaleRule(allowed=["pending", "manual"]), TieredSnapshotAdjustmentLocaleLengthRule(max_length=3600), TieredSnapshotAdjustmentRateRangeRule(min=1.3, max=1359.2)],
    )


class TieredSnapshotAdjustmentModifier(Protocol):
    """One step of the tiered snapshot adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredSnapshotAdjustment, value: float) -> float: ...


@dataclass
class MinimumTieredSnapshotAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredSnapshotAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTieredSnapshotAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredSnapshotAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTieredSnapshotAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredSnapshotAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSnapshotAdjustmentEngine:
    """Runs the tiered snapshot adjustment steps in order and keeps a trace of each."""

    steps: list[TieredSnapshotAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredSnapshotAdjustment) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[TieredSnapshotAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_snapshot_adjustment_engine(flags: Registry) -> TieredSnapshotAdjustmentEngine:
    return TieredSnapshotAdjustmentEngine(
        steps=[MinimumTieredSnapshotAdjustmentAdjuster(minimum=11.8), FlaggedTieredSnapshotAdjustmentAdjuster(flags=flags, flag="tiered-snapshot-adjustment-adaptive", percent=-1.4), PercentTieredSnapshotAdjustmentAdjuster(percent=13.6)],
        trace=[],
        floor=2.3,
        ceiling=95251.9,
    )


@dataclass
class TieredSnapshotAdjustmentView:
    """How screens and exports show a tiered snapshot adjustment."""

    code: str
    title_text: str
    rate_text: str
    priority: str
    locale: str
    status_label: str


def to_tiered_snapshot_adjustment_view(item: TieredSnapshotAdjustment) -> TieredSnapshotAdjustmentView:
    return TieredSnapshotAdjustmentView(
        code=item.code,
        title_text=item.title,
        rate_text=format(item.rate, ".2f"),
        priority=str(item.priority),
        locale=truncate(item.locale, 80),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_snapshot_adjustment_views(
    items: list[TieredSnapshotAdjustment],
) -> list[TieredSnapshotAdjustmentView]:
    views: list[TieredSnapshotAdjustmentView] = []
    for item in items:
        views.append(to_tiered_snapshot_adjustment_view(item))
    return views


def sum_tiered_snapshot_adjustment_view(view: TieredSnapshotAdjustmentView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_priority = int(view.priority)
    return parsed_rate + float(parsed_priority)


def tiered_snapshot_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def tiered_snapshot_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def tiered_snapshot_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_snapshot_drafts_for_adjustment(items: list[SnapshotDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_tiered_snapshot_adjustments_from_draft(items: list[SnapshotDraft]) -> list[TieredSnapshotAdjustment]:
    out: list[TieredSnapshotAdjustment] = []
    for item in items:
        derived = new_tiered_snapshot_adjustment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_tiered_snapshot_adjustment(item: TieredSnapshotAdjustment) -> str:
    return classify_snapshot_draft(item.adjusted_total())
