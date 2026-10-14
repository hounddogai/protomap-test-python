"""Feature view slots: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FeatureViewSlotStatus(StrEnum):
    """Where a feature view slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FeatureViewSlot:
    """One feature view slot, with what the planners need to act on it."""

    code: str
    title: str
    updated_at: int
    notes: str
    pinned: bool
    row_count: int
    expires_at: int
    currency: str
    quantity: int
    status: FeatureViewSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewSlotStatus) -> bool:
        match self.status:
            case FeatureViewSlotStatus.DRAFT:
                match next_:
                    case FeatureViewSlotStatus.ACTIVE | FeatureViewSlotStatus.SUSPENDED:
                        return True
                return False
            case FeatureViewSlotStatus.PENDING:
                match next_:
                    case FeatureViewSlotStatus.ACTIVE | FeatureViewSlotStatus.CLOSED:
                        return True
                return False
            case FeatureViewSlotStatus.ACTIVE:
                match next_:
                    case FeatureViewSlotStatus.SUSPENDED | FeatureViewSlotStatus.CLOSED:
                        return True
                return False
            case FeatureViewSlotStatus.SUSPENDED:
                return next_ == FeatureViewSlotStatus.CLOSED
        return False

    def move_to(self, next_: FeatureViewSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.expires_at) + float(self.updated_at), 2)

    def copy(self) -> FeatureViewSlot:
        return FeatureViewSlot(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            notes=self.notes,
            pinned=self.pinned,
            row_count=self.row_count,
            expires_at=self.expires_at,
            currency=self.currency,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_feature_view_slot(code: str, title: str) -> FeatureViewSlot:
    """Starts a feature view slot in status draft."""
    return FeatureViewSlot(
        code=code,
        title=title,
        updated_at=0,
        notes="",
        pinned=False,
        row_count=0,
        expires_at=0,
        currency="",
        quantity=0,
        status=FeatureViewSlotStatus.DRAFT,
    )


class FeatureViewSlotRule(Protocol):
    """A rule a feature view slot must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewSlot) -> list[str]: ...


@dataclass
class FeatureViewSlotExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewSlot) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewSlotRequiredCurrencyRule:
    message: str

    def check(self, item: FeatureViewSlot) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewSlotCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewSlotValidator:
    """Runs every rule of a feature view slot."""

    rules: list[FeatureViewSlotRule]

    def validate(self, item: FeatureViewSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_slot_validator() -> FeatureViewSlotValidator:
    return FeatureViewSlotValidator(
        rules=[FeatureViewSlotExpiresAtRangeRule(min=120, max=86400), FeatureViewSlotRequiredCurrencyRule(message="feature view slot needs a value"), FeatureViewSlotCodePrefixRule(prefix="OPS")],
    )


class FeatureViewSlotStep(Protocol):
    """One step of the feature view slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewSlot, value: float) -> float: ...


@dataclass
class TieredFeatureViewSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFeatureViewSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFeatureViewSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFeatureViewSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFeatureViewSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleFeatureViewSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FeatureViewSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FeatureViewSlotEngine:
    """Runs the feature view slot steps in order and keeps a trace of each."""

    steps: list[FeatureViewSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewSlot) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_slot_engine(flags: Registry) -> FeatureViewSlotEngine:
    return FeatureViewSlotEngine(
        steps=[TieredFeatureViewSlotAdjuster(bounds=[2184.0, 5003.0, 7061.0, 9823.0], rates=[1.16, 0.85, 0.82, 0.9]), RoundingFeatureViewSlotAdjuster(step=5.0), FlaggedFeatureViewSlotAdjuster(flags=flags, flag="feature-view-slot-primary", percent=2.1), MinimumFeatureViewSlotAdjuster(minimum=29.8), CapFeatureViewSlotAdjuster(cap=35024.0), TitleFeatureViewSlotAdjuster(factors={"east": 1.07, "south": 0.79, "north": 1.14})],
        trace=[],
        floor=0.7,
        ceiling=7903.8,
    )


@dataclass
class FeatureViewSlotView:
    """How screens and exports show a feature view slot."""

    code: str
    title: str
    updated_at_text: str
    notes_text: str
    pinned: str
    row_count: str
    expires_at_text: str
    currency_text: str
    quantity: str
    status_label: str


def to_feature_view_slot_view(item: FeatureViewSlot) -> FeatureViewSlotView:
    return FeatureViewSlotView(
        code=item.code,
        title=truncate(item.title, 120),
        updated_at_text=str(item.updated_at),
        notes_text=truncate(item.notes, 64),
        pinned=f"{item.pinned}",
        row_count=str(item.row_count),
        expires_at_text=str(item.expires_at),
        currency_text=item.currency,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_slot_views(items: list[FeatureViewSlot]) -> list[FeatureViewSlotView]:
    views: list[FeatureViewSlotView] = []
    for item in items:
        views.append(to_feature_view_slot_view(item))
    return views


def sum_feature_view_slot_view(view: FeatureViewSlotView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_row_count = int(view.row_count)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_updated_at) + float(parsed_row_count) + float(parsed_expires_at)


@dataclass
class FeatureViewSlotReport:
    """Totals of feature view slots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_feature_view_slot_report(title: str, items: list[FeatureViewSlot], clock: Clock) -> FeatureViewSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_feature_view_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_feature_view_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
