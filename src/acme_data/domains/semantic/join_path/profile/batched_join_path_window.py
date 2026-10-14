"""Batched join path windows: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.measure_profile.fallback_measure_profile import (
    classify_fallback_measure_profile,
)
from acme_data.domains.semantic.measure.measure_profile.manual_measure_assignment import ManualMeasureAssignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedJoinPathWindowStatus(StrEnum):
    """Where a batched join path window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedJoinPathWindow:
    """A batched join path window as the join path team keeps it."""

    code: str
    title: str
    owner_id: str
    limit: int
    row_count: int
    column: str
    description: str
    category: str
    pinned: bool
    status: BatchedJoinPathWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedJoinPathWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedJoinPathWindowStatus) -> bool:
        match self.status:
            case BatchedJoinPathWindowStatus.DRAFT:
                match next_:
                    case BatchedJoinPathWindowStatus.SUSPENDED | BatchedJoinPathWindowStatus.CLOSED:
                        return True
                return False
            case BatchedJoinPathWindowStatus.PENDING:
                match next_:
                    case BatchedJoinPathWindowStatus.SUSPENDED:
                        return True
                return False
            case BatchedJoinPathWindowStatus.ACTIVE:
                match next_:
                    case BatchedJoinPathWindowStatus.SUSPENDED:
                        return True
                return False
            case BatchedJoinPathWindowStatus.SUSPENDED:
                match next_:
                    case BatchedJoinPathWindowStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedJoinPathWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched join path window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_load(self) -> float:
        return round(float(self.limit) + float(self.row_count), 2)

    def copy(self) -> BatchedJoinPathWindow:
        return BatchedJoinPathWindow(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            limit=self.limit,
            row_count=self.row_count,
            column=self.column,
            description=self.description,
            category=self.category,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_join_path_window(code: str, title: str) -> BatchedJoinPathWindow:
    """Starts a batched join path window in status draft."""
    return BatchedJoinPathWindow(
        code=code,
        title=title,
        owner_id="",
        limit=0,
        row_count=0,
        column="",
        description="",
        category="",
        pinned=False,
        status=BatchedJoinPathWindowStatus.DRAFT,
    )


class BatchedJoinPathWindowRule(Protocol):
    """A rule a batched join path window must pass. Check returns its problems, or none."""

    def check(self, item: BatchedJoinPathWindow) -> list[str]: ...


@dataclass
class BatchedJoinPathWindowPinnedGuardRule:
    limit: int

    def check(self, item: BatchedJoinPathWindow) -> list[str]:
        if item.pinned and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while pinned"]
        return []


@dataclass
class BatchedJoinPathWindowLimitRangeRule:
    min: int
    max: int

    def check(self, item: BatchedJoinPathWindow) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedJoinPathWindowTitleLengthRule:
    max_length: int

    def check(self, item: BatchedJoinPathWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedJoinPathWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedJoinPathWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class BatchedJoinPathWindowOwnerIdLengthRule:
    max_length: int

    def check(self, item: BatchedJoinPathWindow) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedJoinPathWindowCodeLengthRule:
    max_length: int

    def check(self, item: BatchedJoinPathWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedJoinPathWindowValidator:
    """Runs every rule of a batched join path window."""

    rules: list[BatchedJoinPathWindowRule]

    def validate(self, item: BatchedJoinPathWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedJoinPathWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedJoinPathWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_join_path_window_validator() -> BatchedJoinPathWindowValidator:
    return BatchedJoinPathWindowValidator(
        rules=[BatchedJoinPathWindowPinnedGuardRule(limit=80), BatchedJoinPathWindowLimitRangeRule(min=16, max=1000), BatchedJoinPathWindowTitleLengthRule(max_length=120), BatchedJoinPathWindowAllowedCodeRule(allowed=[]), BatchedJoinPathWindowOwnerIdLengthRule(max_length=80), BatchedJoinPathWindowCodeLengthRule(max_length=3600)],
    )


class BatchedJoinPathWindowFactor(Protocol):
    """One step of the batched join path window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedJoinPathWindow, value: float) -> float: ...


@dataclass
class TieredBatchedJoinPathWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedJoinPathWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBatchedJoinPathWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedJoinPathWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedBatchedJoinPathWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedJoinPathWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedJoinPathWindowEngine:
    """Runs the batched join path window steps in order and keeps a trace of each."""

    steps: list[BatchedJoinPathWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedJoinPathWindow) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedJoinPathWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_join_path_window_engine(flags: Registry) -> BatchedJoinPathWindowEngine:
    return BatchedJoinPathWindowEngine(
        steps=[TieredBatchedJoinPathWindowAdjuster(bounds=[721.0, 1972.0, 5899.0], rates=[1.09, 1.11, 0.96]), RoundingBatchedJoinPathWindowAdjuster(step=0.1), FlaggedBatchedJoinPathWindowAdjuster(flags=flags, flag="batched-join-path-window-batched", percent=5.4)],
        trace=[],
        floor=2.7,
        ceiling=86628.1,
    )


@dataclass
class BatchedJoinPathWindowView:
    """How screens and exports show a batched join path window."""

    code_text: str
    title: str
    owner_id: str
    limit_text: str
    row_count: str
    column: str
    description: str
    category_text: str
    pinned_text: str
    status_label: str


def to_batched_join_path_window_view(item: BatchedJoinPathWindow) -> BatchedJoinPathWindowView:
    return BatchedJoinPathWindowView(
        code_text=item.code,
        title=item.title,
        owner_id=item.owner_id,
        limit_text=str(item.limit),
        row_count=str(item.row_count),
        column=item.column,
        description=item.description,
        category_text=item.category,
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_join_path_window_views(items: list[BatchedJoinPathWindow]) -> list[BatchedJoinPathWindowView]:
    views: list[BatchedJoinPathWindowView] = []
    for item in items:
        views.append(to_batched_join_path_window_view(item))
    return views


def sum_batched_join_path_window_view(view: BatchedJoinPathWindowView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_limit) + float(parsed_row_count)


@dataclass
class BatchedJoinPathWindowReport:
    """Totals of batched join path windows by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_batched_join_path_window_report(
    title: str,
    items: list[BatchedJoinPathWindow],
    clock: Clock,
) -> BatchedJoinPathWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return BatchedJoinPathWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_batched_join_path_window(score: float) -> str:
    """Names the band a batched join path window score falls in."""
    if score < 11.1:
        return "high"
    if score < 11.7:
        return "ok"
    if score < 22.1:
        return "medium"
    if score < 56.0:
        return "elevated"
    return "watch"


def normalize_batched_join_path_window_code(code: str) -> str:
    """Puts a batched join path window code in its canonical BJPW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BJPW-"):
        return clean
    return f"BJPW-{clean.replace(' ', '-')}"


def batched_join_path_window_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_batched_join_path_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-join-path-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_manual_measure_assignments_for_window(items: list[ManualMeasureAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_batched_join_path_windows_from_assignment(
    items: list[ManualMeasureAssignment],
) -> list[BatchedJoinPathWindow]:
    out: list[BatchedJoinPathWindow] = []
    for item in items:
        derived = new_batched_join_path_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_batched_join_path_window(item: BatchedJoinPathWindow) -> str:
    return classify_fallback_measure_profile(item.weighted_load())
