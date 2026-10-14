"""Manual join path exceptions: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.view_assignment.pending_view_plan import (
    PendingViewPlan,
    classify_pending_view_plan,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualJoinPathExceptionStatus(StrEnum):
    """Where a manual join path exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualJoinPathException:
    """The record of a manual join path exception and its current status."""

    code: str
    title: str
    owner_id: str
    expires_at: int
    column: str
    updated_at: int
    rate: float
    status: ManualJoinPathExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualJoinPathExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualJoinPathExceptionStatus) -> bool:
        match self.status:
            case ManualJoinPathExceptionStatus.DRAFT:
                return next_ == ManualJoinPathExceptionStatus.ACTIVE
            case ManualJoinPathExceptionStatus.PENDING:
                match next_:
                    case ManualJoinPathExceptionStatus.SUSPENDED | ManualJoinPathExceptionStatus.CLOSED:
                        return True
                return False
            case ManualJoinPathExceptionStatus.ACTIVE:
                match next_:
                    case ManualJoinPathExceptionStatus.SUSPENDED:
                        return True
                return False
            case ManualJoinPathExceptionStatus.SUSPENDED:
                return next_ == ManualJoinPathExceptionStatus.CLOSED
        return False

    def move_to(self, next_: ManualJoinPathExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual join path exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'manual join path exception'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.rate * float(self.updated_at), 2)

    def copy(self) -> ManualJoinPathException:
        return ManualJoinPathException(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            expires_at=self.expires_at,
            column=self.column,
            updated_at=self.updated_at,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_join_path_exception(code: str, title: str) -> ManualJoinPathException:
    """Starts a manual join path exception in status draft."""
    return ManualJoinPathException(
        code=code,
        title=title,
        owner_id="",
        expires_at=0,
        column="",
        updated_at=0,
        rate=0.0,
        status=ManualJoinPathExceptionStatus.DRAFT,
    )


class ManualJoinPathExceptionRule(Protocol):
    """A rule a manual join path exception must pass. Check returns its problems, or none."""

    def check(self, item: ManualJoinPathException) -> list[str]: ...


@dataclass
class ManualJoinPathExceptionTitleLengthRule:
    max_length: int

    def check(self, item: ManualJoinPathException) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualJoinPathExceptionRequiredCodeRule:
    message: str

    def check(self, item: ManualJoinPathException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualJoinPathExceptionCodeLengthRule:
    max_length: int

    def check(self, item: ManualJoinPathException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualJoinPathExceptionValidator:
    """Runs every rule of a manual join path exception."""

    rules: list[ManualJoinPathExceptionRule]

    def validate(self, item: ManualJoinPathException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualJoinPathException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualJoinPathException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_join_path_exception_validator() -> ManualJoinPathExceptionValidator:
    return ManualJoinPathExceptionValidator(
        rules=[ManualJoinPathExceptionTitleLengthRule(max_length=86400), ManualJoinPathExceptionRequiredCodeRule(message="manual join path exception needs this field"), ManualJoinPathExceptionCodeLengthRule(max_length=3600)],
    )


class ManualJoinPathExceptionFactor(Protocol):
    """One step of the manual join path exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualJoinPathException, value: float) -> float: ...


@dataclass
class ManualJoinPathExceptionRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ManualJoinPathException, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class RoundingManualJoinPathExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualJoinPathException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleManualJoinPathExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualJoinPathException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapManualJoinPathExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualJoinPathException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualJoinPathExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualJoinPathException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualJoinPathExceptionEngine:
    """Runs the manual join path exception steps in order and keeps a trace of each."""

    steps: list[ManualJoinPathExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualJoinPathException) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualJoinPathException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_join_path_exception_engine(flags: Registry) -> ManualJoinPathExceptionEngine:
    return ManualJoinPathExceptionEngine(
        steps=[ManualJoinPathExceptionRateOffsetAdjuster(weight=0.65), RoundingManualJoinPathExceptionAdjuster(step=0.25), TitleManualJoinPathExceptionAdjuster(factors={"central": 1.11}), CapManualJoinPathExceptionAdjuster(cap=12200.0), FlaggedManualJoinPathExceptionAdjuster(flags=flags, flag="manual-join-path-exception-scheduled", percent=7.7)],
        trace=[],
        floor=4.1,
        ceiling=21159.3,
    )


@dataclass
class ManualJoinPathExceptionView:
    """How screens and exports show a manual join path exception."""

    code_text: str
    title_text: str
    owner_id: str
    expires_at: str
    column: str
    updated_at: str
    rate: str
    status_label: str


def to_manual_join_path_exception_view(item: ManualJoinPathException) -> ManualJoinPathExceptionView:
    return ManualJoinPathExceptionView(
        code_text=truncate(item.code, 40),
        title_text=truncate(item.title, 120),
        owner_id=item.owner_id,
        expires_at=str(item.expires_at),
        column=truncate(item.column, 80),
        updated_at=str(item.updated_at),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_join_path_exception_views(items: list[ManualJoinPathException]) -> list[ManualJoinPathExceptionView]:
    views: list[ManualJoinPathExceptionView] = []
    for item in items:
        views.append(to_manual_join_path_exception_view(item))
    return views


def sum_manual_join_path_exception_view(view: ManualJoinPathExceptionView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_updated_at = int(view.updated_at)
    parsed_rate = float(view.rate)
    return float(parsed_expires_at) + float(parsed_updated_at) + parsed_rate


@dataclass
class ManualJoinPathExceptionReport:
    """Totals of manual join path exceptions by title."""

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


def build_manual_join_path_exception_report(
    title: str,
    items: list[ManualJoinPathException],
    clock: Clock,
) -> ManualJoinPathExceptionReport:
    groups: dict[str, list[ManualJoinPathException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualJoinPathException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return ManualJoinPathExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_manual_join_path_exception(score: float) -> str:
    """Names the band a manual join path exception score falls in."""
    if score < 26.0:
        return "minimal"
    if score < 79.2:
        return "ok"
    if score < 79.8:
        return "medium"
    if score < 97.8:
        return "elevated"
    return "critical"


def manual_join_path_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74578.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74578.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_join_path_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_pending_view_plans_for_exception(items: list[PendingViewPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_manual_join_path_exceptions_from_plan(items: list[PendingViewPlan]) -> list[ManualJoinPathException]:
    out: list[ManualJoinPathException] = []
    for item in items:
        derived = new_manual_join_path_exception(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_manual_join_path_exception(item: ManualJoinPathException) -> str:
    return classify_pending_view_plan(item.net_exposure())
