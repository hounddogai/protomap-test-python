"""Legacy profile exceptions: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_request.primary_quarantine_override import (
    PrimaryQuarantineOverride,
    classify_primary_quarantine_override,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyProfileExceptionStatus(StrEnum):
    """Where a legacy profile exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyProfileException:
    """A legacy profile exception. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    attempts: int
    window_days: int
    active: bool
    ends_at: int
    external_ref: str
    status: LegacyProfileExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyProfileExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyProfileExceptionStatus) -> bool:
        match self.status:
            case LegacyProfileExceptionStatus.OPEN:
                match next_:
                    case LegacyProfileExceptionStatus.RESOLVED:
                        return True
                return False
            case LegacyProfileExceptionStatus.IN_REVIEW:
                match next_:
                    case LegacyProfileExceptionStatus.RESOLVED | LegacyProfileExceptionStatus.REOPENED:
                        return True
                return False
            case LegacyProfileExceptionStatus.RESOLVED:
                return next_ == LegacyProfileExceptionStatus.REOPENED
            case LegacyProfileExceptionStatus.REOPENED:
                match next_:
                    case LegacyProfileExceptionStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyProfileExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy profile exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy profile exception'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.attempts) - float(self.window_days), 2)

    def copy(self) -> LegacyProfileException:
        return LegacyProfileException(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            attempts=self.attempts,
            window_days=self.window_days,
            active=self.active,
            ends_at=self.ends_at,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_profile_exception(code: str, name: str) -> LegacyProfileException:
    """Starts a legacy profile exception in status open."""
    return LegacyProfileException(
        code=code,
        name=name,
        null_ratio=0.0,
        attempts=0,
        window_days=0,
        active=False,
        ends_at=0,
        external_ref="",
        status=LegacyProfileExceptionStatus.OPEN,
    )


class LegacyProfileExceptionRule(Protocol):
    """A rule a legacy profile exception must pass. Check returns its problems, or none."""

    def check(self, item: LegacyProfileException) -> list[str]: ...


@dataclass
class LegacyProfileExceptionRequiredExternalRefRule:
    message: str

    def check(self, item: LegacyProfileException) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyProfileExceptionCodeLengthRule:
    max_length: int

    def check(self, item: LegacyProfileException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyProfileExceptionCodePrefixRule:
    prefix: str

    def check(self, item: LegacyProfileException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyProfileExceptionAllowedNameRule:
    allowed: list[str]

    def check(self, item: LegacyProfileException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class LegacyProfileExceptionRequiredCodeRule:
    message: str

    def check(self, item: LegacyProfileException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyProfileExceptionValidator:
    """Runs every rule of a legacy profile exception."""

    rules: list[LegacyProfileExceptionRule]

    def validate(self, item: LegacyProfileException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyProfileException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyProfileException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_profile_exception_validator() -> LegacyProfileExceptionValidator:
    return LegacyProfileExceptionValidator(
        rules=[LegacyProfileExceptionRequiredExternalRefRule(message="legacy profile exception needs a value"), LegacyProfileExceptionCodeLengthRule(max_length=32), LegacyProfileExceptionCodePrefixRule(prefix="Q"), LegacyProfileExceptionAllowedNameRule(allowed=[]), LegacyProfileExceptionRequiredCodeRule(message="legacy profile exception needs a value")],
    )


class LegacyProfileExceptionStep(Protocol):
    """One step of the legacy profile exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyProfileException, value: float) -> float: ...


@dataclass
class LegacyProfileExceptionEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: LegacyProfileException, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class NameLegacyProfileExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyProfileException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLegacyProfileExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyProfileException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyProfileExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyProfileException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLegacyProfileExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyProfileException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyProfileExceptionEngine:
    """Runs the legacy profile exception steps in order and keeps a trace of each."""

    steps: list[LegacyProfileExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyProfileException) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[LegacyProfileException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_profile_exception_engine() -> LegacyProfileExceptionEngine:
    return LegacyProfileExceptionEngine(
        steps=[LegacyProfileExceptionEndsAtOffsetAdjuster(weight=0.27), NameLegacyProfileExceptionAdjuster(factors={"east": 0.99, "north": 1.28}), TieredLegacyProfileExceptionAdjuster(bounds=[2120.0, 7271.0], rates=[1.11, 1.02]), RoundingLegacyProfileExceptionAdjuster(step=0.1), PercentLegacyProfileExceptionAdjuster(percent=15.3)],
        trace=[],
        floor=2.0,
        ceiling=73451.8,
    )


@dataclass
class LegacyProfileExceptionView:
    """How screens and exports show a legacy profile exception."""

    code: str
    name: str
    null_ratio_text: str
    attempts: str
    window_days: str
    active: str
    ends_at: str
    external_ref: str
    status_label: str


def to_legacy_profile_exception_view(item: LegacyProfileException) -> LegacyProfileExceptionView:
    return LegacyProfileExceptionView(
        code=item.code,
        name=truncate(item.name, 120),
        null_ratio_text=format(item.null_ratio, ".2f"),
        attempts=str(item.attempts),
        window_days=str(item.window_days),
        active=f"{item.active}",
        ends_at=str(item.ends_at),
        external_ref=truncate(item.external_ref, 64),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_profile_exception_views(items: list[LegacyProfileException]) -> list[LegacyProfileExceptionView]:
    views: list[LegacyProfileExceptionView] = []
    for item in items:
        views.append(to_legacy_profile_exception_view(item))
    return views


def sum_legacy_profile_exception_view(view: LegacyProfileExceptionView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_attempts = int(view.attempts)
    parsed_window_days = int(view.window_days)
    return parsed_null_ratio + float(parsed_attempts) + float(parsed_window_days)


@dataclass
class LegacyProfileExceptionReport:
    """Totals of legacy profile exceptions by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_legacy_profile_exception_report(
    title: str,
    items: list[LegacyProfileException],
    clock: Clock,
) -> LegacyProfileExceptionReport:
    groups: dict[str, list[LegacyProfileException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyProfileException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return LegacyProfileExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_profile_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39890.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39890.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_profile_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_primary_quarantine_overrides_for_exception(
    items: list[PrimaryQuarantineOverride],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_profile_exceptions_from_override(
    items: list[PrimaryQuarantineOverride],
) -> list[LegacyProfileException]:
    out: list[LegacyProfileException] = []
    for item in items:
        derived = new_legacy_profile_exception(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_legacy_profile_exception(item: LegacyProfileException) -> str:
    return classify_primary_quarantine_override(item.effective_load())
