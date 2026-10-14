"""Default profile exceptions: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.threshold.legacy_rule_set_threshold import legacy_rule_set_threshold_bucket
from acme_data.domains.quality.rule_set.threshold.manual_rule_set_group import ManualRuleSetGroup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultProfileExceptionStatus(StrEnum):
    """Where a default profile exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultProfileException:
    """A default profile exception. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    external_ref: str
    pinned: bool
    amount: float
    status: DefaultProfileExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultProfileExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultProfileExceptionStatus) -> bool:
        match self.status:
            case DefaultProfileExceptionStatus.PLANNED:
                return next_ == DefaultProfileExceptionStatus.IN_PROGRESS or next_ == DefaultProfileExceptionStatus.COMPLETED
            case DefaultProfileExceptionStatus.SCHEDULED:
                return next_ == DefaultProfileExceptionStatus.IN_PROGRESS
            case DefaultProfileExceptionStatus.IN_PROGRESS:
                match next_:
                    case DefaultProfileExceptionStatus.COMPLETED:
                        return True
                return False
            case DefaultProfileExceptionStatus.COMPLETED:
                return next_ == DefaultProfileExceptionStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultProfileExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default profile exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> DefaultProfileException:
        return DefaultProfileException(
            code=self.code,
            title=self.title,
            summary=self.summary,
            external_ref=self.external_ref,
            pinned=self.pinned,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_profile_exception(code: str, title: str) -> DefaultProfileException:
    """Starts a default profile exception in status planned."""
    return DefaultProfileException(
        code=code,
        title=title,
        summary="",
        external_ref="",
        pinned=False,
        amount=0.0,
        status=DefaultProfileExceptionStatus.PLANNED,
    )


class DefaultProfileExceptionRule(Protocol):
    """A rule a default profile exception must pass. Check returns its problems, or none."""

    def check(self, item: DefaultProfileException) -> list[str]: ...


@dataclass
class DefaultProfileExceptionRequiredCodeRule:
    message: str

    def check(self, item: DefaultProfileException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultProfileExceptionSummaryLengthRule:
    max_length: int

    def check(self, item: DefaultProfileException) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultProfileExceptionCodeLengthRule:
    max_length: int

    def check(self, item: DefaultProfileException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultProfileExceptionRequiredTitleRule:
    message: str

    def check(self, item: DefaultProfileException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultProfileExceptionValidator:
    """Runs every rule of a default profile exception."""

    rules: list[DefaultProfileExceptionRule]

    def validate(self, item: DefaultProfileException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultProfileException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultProfileException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_profile_exception_validator() -> DefaultProfileExceptionValidator:
    return DefaultProfileExceptionValidator(
        rules=[DefaultProfileExceptionRequiredCodeRule(message="default profile exception needs this field"), DefaultProfileExceptionSummaryLengthRule(max_length=32), DefaultProfileExceptionCodeLengthRule(max_length=64), DefaultProfileExceptionRequiredTitleRule(message="default profile exception needs a value")],
    )


class DefaultProfileExceptionModifier(Protocol):
    """One step of the default profile exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultProfileException, value: float) -> float: ...


@dataclass
class MinimumDefaultProfileExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultProfileException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDefaultProfileExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultProfileException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultProfileExceptionAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: DefaultProfileException, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class DefaultProfileExceptionEngine:
    """Runs the default profile exception steps in order and keeps a trace of each."""

    steps: list[DefaultProfileExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultProfileException) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultProfileException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_profile_exception_engine(flags: Registry) -> DefaultProfileExceptionEngine:
    return DefaultProfileExceptionEngine(
        steps=[MinimumDefaultProfileExceptionAdjuster(minimum=24.8), FlaggedDefaultProfileExceptionAdjuster(flags=flags, flag="default-profile-exception-batched", percent=-3.8), DefaultProfileExceptionAmountOffsetAdjuster(weight=0.06)],
        trace=[],
        floor=4.5,
        ceiling=33469.8,
    )


@dataclass
class DefaultProfileExceptionView:
    """How screens and exports show a default profile exception."""

    code: str
    title: str
    summary: str
    external_ref: str
    pinned: str
    amount: str
    status_label: str


def to_default_profile_exception_view(item: DefaultProfileException) -> DefaultProfileExceptionView:
    return DefaultProfileExceptionView(
        code=item.code,
        title=item.title,
        summary=truncate(item.summary, 120),
        external_ref=truncate(item.external_ref, 120),
        pinned=f"{item.pinned}",
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_profile_exception_views(items: list[DefaultProfileException]) -> list[DefaultProfileExceptionView]:
    views: list[DefaultProfileExceptionView] = []
    for item in items:
        views.append(to_default_profile_exception_view(item))
    return views


def sum_default_profile_exception_view(view: DefaultProfileExceptionView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class DefaultProfileExceptionReport:
    """Totals of default profile exceptions by title."""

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


def build_default_profile_exception_report(
    title: str,
    items: list[DefaultProfileException],
    clock: Clock,
) -> DefaultProfileExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultProfileExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_profile_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5985.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5985.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_profile_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_manual_rule_set_groups_for_exception(items: list[ManualRuleSetGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_default_profile_exceptions_from_group(items: list[ManualRuleSetGroup]) -> list[DefaultProfileException]:
    out: list[DefaultProfileException] = []
    for item in items:
        derived = new_default_profile_exception(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_default_profile_exception(item: DefaultProfileException) -> str:
    return legacy_rule_set_threshold_bucket(item.measured_value())
