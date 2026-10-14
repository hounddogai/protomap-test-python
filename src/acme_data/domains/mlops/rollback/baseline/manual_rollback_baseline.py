"""Manual rollback baselines: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualRollbackBaselineStatus(StrEnum):
    """Where a manual rollback baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualRollbackBaseline:
    """The record of a manual rollback baseline and its current status."""

    code: str
    title: str
    model_id: str
    maximum: float
    updated_at: int
    attempts: int
    watermark: int
    status: ManualRollbackBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRollbackBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualRollbackBaselineStatus) -> bool:
        match self.status:
            case ManualRollbackBaselineStatus.DRAFT:
                return next_ == ManualRollbackBaselineStatus.PENDING or next_ == ManualRollbackBaselineStatus.ACTIVE
            case ManualRollbackBaselineStatus.PENDING:
                return next_ == ManualRollbackBaselineStatus.SUSPENDED
            case ManualRollbackBaselineStatus.ACTIVE:
                match next_:
                    case ManualRollbackBaselineStatus.SUSPENDED | ManualRollbackBaselineStatus.CLOSED:
                        return True
                return False
            case ManualRollbackBaselineStatus.SUSPENDED:
                return next_ == ManualRollbackBaselineStatus.CLOSED
        return False

    def move_to(self, next_: ManualRollbackBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual rollback baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_volume(self) -> float:
        return round(float(self.attempts) * float(self.updated_at), 2)

    def copy(self) -> ManualRollbackBaseline:
        return ManualRollbackBaseline(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            maximum=self.maximum,
            updated_at=self.updated_at,
            attempts=self.attempts,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_rollback_baseline(code: str, title: str) -> ManualRollbackBaseline:
    """Starts a manual rollback baseline in status draft."""
    return ManualRollbackBaseline(
        code=code,
        title=title,
        model_id="",
        maximum=0.0,
        updated_at=0,
        attempts=0,
        watermark=0,
        status=ManualRollbackBaselineStatus.DRAFT,
    )


class ManualRollbackBaselineRule(Protocol):
    """A rule a manual rollback baseline must pass. Check returns its problems, or none."""

    def check(self, item: ManualRollbackBaseline) -> list[str]: ...


@dataclass
class ManualRollbackBaselineMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ManualRollbackBaseline) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualRollbackBaselineRequiredCodeRule:
    message: str

    def check(self, item: ManualRollbackBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRollbackBaselineRequiredTitleRule:
    message: str

    def check(self, item: ManualRollbackBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRollbackBaselineUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualRollbackBaseline) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ManualRollbackBaselineValidator:
    """Runs every rule of a manual rollback baseline."""

    rules: list[ManualRollbackBaselineRule]

    def validate(self, item: ManualRollbackBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualRollbackBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRollbackBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_rollback_baseline_validator() -> ManualRollbackBaselineValidator:
    return ManualRollbackBaselineValidator(
        rules=[ManualRollbackBaselineMaximumRangeRule(min=3.3, max=2595.6), ManualRollbackBaselineRequiredCodeRule(message="manual rollback baseline needs a value"), ManualRollbackBaselineRequiredTitleRule(message="manual rollback baseline needs this field"), ManualRollbackBaselineUpdatedAtRangeRule(min=64, max=120)],
    )


class ManualRollbackBaselineStep(Protocol):
    """One step of the manual rollback baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRollbackBaseline, value: float) -> float: ...


@dataclass
class MinimumManualRollbackBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualRollbackBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualRollbackBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualRollbackBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualRollbackBaselineMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: ManualRollbackBaseline, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class PercentManualRollbackBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualRollbackBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedManualRollbackBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRollbackBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualRollbackBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualRollbackBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualRollbackBaselineEngine:
    """Runs the manual rollback baseline steps in order and keeps a trace of each."""

    steps: list[ManualRollbackBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualRollbackBaseline) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRollbackBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_rollback_baseline_engine(flags: Registry) -> ManualRollbackBaselineEngine:
    return ManualRollbackBaselineEngine(
        steps=[MinimumManualRollbackBaselineAdjuster(minimum=11.2), CapManualRollbackBaselineAdjuster(cap=38178.0), ManualRollbackBaselineMaximumOffsetAdjuster(weight=1.11), PercentManualRollbackBaselineAdjuster(percent=14.3), FlaggedManualRollbackBaselineAdjuster(flags=flags, flag="manual-rollback-baseline-regional", percent=-3.2), RoundingManualRollbackBaselineAdjuster(step=0.1)],
        trace=[],
        floor=2.7,
        ceiling=36560.2,
    )


@dataclass
class ManualRollbackBaselineView:
    """How screens and exports show a manual rollback baseline."""

    code: str
    title: str
    model_id_text: str
    maximum: str
    updated_at: str
    attempts: str
    watermark_text: str
    status_label: str


def to_manual_rollback_baseline_view(item: ManualRollbackBaseline) -> ManualRollbackBaselineView:
    return ManualRollbackBaselineView(
        code=item.code,
        title=truncate(item.title, 120),
        model_id_text=item.model_id,
        maximum=format(item.maximum, ".2f"),
        updated_at=str(item.updated_at),
        attempts=str(item.attempts),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_manual_rollback_baseline_views(items: list[ManualRollbackBaseline]) -> list[ManualRollbackBaselineView]:
    views: list[ManualRollbackBaselineView] = []
    for item in items:
        views.append(to_manual_rollback_baseline_view(item))
    return views


def sum_manual_rollback_baseline_view(view: ManualRollbackBaselineView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_updated_at = int(view.updated_at)
    parsed_attempts = int(view.attempts)
    return parsed_maximum + float(parsed_updated_at) + float(parsed_attempts)


@dataclass
class ManualRollbackBaselineReport:
    """Totals of manual rollback baselines by title."""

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


def build_manual_rollback_baseline_report(
    title: str,
    items: list[ManualRollbackBaseline],
    clock: Clock,
) -> ManualRollbackBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ManualRollbackBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_rollback_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_rollback_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_manual_rollback_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-rollback-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_manual_rollback_baseline(score: float) -> str:
    """Names the band a manual rollback baseline score falls in."""
    if score < 21.3:
        return "ok"
    if score < 32.0:
        return "high"
    if score < 46.3:
        return "elevated"
    return "watch"
