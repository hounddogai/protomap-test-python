"""Scheduled evaluation entries: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.view_manifest.fallback_feature_view_manifest import (
    normalize_fallback_feature_view_manifest_code,
)
from acme_data.domains.mlops.feature_view.view_manifest.rolling_feature_view_record import RollingFeatureViewRecord
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledEvaluationEntryStatus(StrEnum):
    """Where a scheduled evaluation entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledEvaluationEntry:
    """The record of a scheduled evaluation entry and its current status."""

    code: str
    title: str
    locale: str
    schema_version: int
    ends_at: int
    version: int
    status: ScheduledEvaluationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationEntryStatus) -> bool:
        match self.status:
            case ScheduledEvaluationEntryStatus.PROPOSED:
                match next_:
                    case ScheduledEvaluationEntryStatus.APPROVED | ScheduledEvaluationEntryStatus.REJECTED:
                        return True
                return False
            case ScheduledEvaluationEntryStatus.APPROVED:
                return next_ == ScheduledEvaluationEntryStatus.REJECTED
            case ScheduledEvaluationEntryStatus.REJECTED:
                match next_:
                    case ScheduledEvaluationEntryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledEvaluationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.schema_version) * float(self.ends_at), 2)

    def copy(self) -> ScheduledEvaluationEntry:
        return ScheduledEvaluationEntry(
            code=self.code,
            title=self.title,
            locale=self.locale,
            schema_version=self.schema_version,
            ends_at=self.ends_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_evaluation_entry(code: str, title: str) -> ScheduledEvaluationEntry:
    """Starts a scheduled evaluation entry in status proposed."""
    return ScheduledEvaluationEntry(
        code=code,
        title=title,
        locale="",
        schema_version=0,
        ends_at=0,
        version=0,
        status=ScheduledEvaluationEntryStatus.PROPOSED,
    )


class ScheduledEvaluationEntryRule(Protocol):
    """A rule a scheduled evaluation entry must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledEvaluationEntry) -> list[str]: ...


@dataclass
class ScheduledEvaluationEntryRequiredLocaleRule:
    message: str

    def check(self, item: ScheduledEvaluationEntry) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationEntryRequiredTitleRule:
    message: str

    def check(self, item: ScheduledEvaluationEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationEntryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduledEvaluationEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class ScheduledEvaluationEntryValidator:
    """Runs every rule of a scheduled evaluation entry."""

    rules: list[ScheduledEvaluationEntryRule]

    def validate(self, item: ScheduledEvaluationEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledEvaluationEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledEvaluationEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_evaluation_entry_validator() -> ScheduledEvaluationEntryValidator:
    return ScheduledEvaluationEntryValidator(
        rules=[ScheduledEvaluationEntryRequiredLocaleRule(message="scheduled evaluation entry needs an entry"), ScheduledEvaluationEntryRequiredTitleRule(message="scheduled evaluation entry needs an entry"), ScheduledEvaluationEntryAllowedTitleRule(allowed=["regional"])],
    )


class ScheduledEvaluationEntryStep(Protocol):
    """One step of the scheduled evaluation entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledEvaluationEntry, value: float) -> float: ...


@dataclass
class PercentScheduledEvaluationEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledEvaluationEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledEvaluationEntryEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ScheduledEvaluationEntry, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredScheduledEvaluationEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledEvaluationEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledEvaluationEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledEvaluationEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleScheduledEvaluationEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ScheduledEvaluationEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledEvaluationEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledEvaluationEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledEvaluationEntryEngine:
    """Runs the scheduled evaluation entry steps in order and keeps a trace of each."""

    steps: list[ScheduledEvaluationEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledEvaluationEntry) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledEvaluationEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_evaluation_entry_engine() -> ScheduledEvaluationEntryEngine:
    return ScheduledEvaluationEntryEngine(
        steps=[PercentScheduledEvaluationEntryAdjuster(percent=11.0), ScheduledEvaluationEntryEndsAtOffsetAdjuster(weight=0.86), TieredScheduledEvaluationEntryAdjuster(bounds=[1849.0, 2188.0, 9735.0], rates=[1.06, 1.14, 1.1]), CapScheduledEvaluationEntryAdjuster(cap=28980.0), LocaleScheduledEvaluationEntryAdjuster(factors={"retail": 1.24, "south": 0.85}), RoundingScheduledEvaluationEntryAdjuster(step=1.0)],
        trace=[],
        floor=4.2,
        ceiling=17704.8,
    )


@dataclass
class ScheduledEvaluationEntryView:
    """How screens and exports show a scheduled evaluation entry."""

    code: str
    title_text: str
    locale: str
    schema_version: str
    ends_at: str
    version: str
    status_label: str


def to_scheduled_evaluation_entry_view(item: ScheduledEvaluationEntry) -> ScheduledEvaluationEntryView:
    return ScheduledEvaluationEntryView(
        code=truncate(item.code, 64),
        title_text=item.title,
        locale=item.locale,
        schema_version=str(item.schema_version),
        ends_at=str(item.ends_at),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_evaluation_entry_views(
    items: list[ScheduledEvaluationEntry],
) -> list[ScheduledEvaluationEntryView]:
    views: list[ScheduledEvaluationEntryView] = []
    for item in items:
        views.append(to_scheduled_evaluation_entry_view(item))
    return views


def sum_scheduled_evaluation_entry_view(view: ScheduledEvaluationEntryView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_ends_at = int(view.ends_at)
    parsed_version = int(view.version)
    return float(parsed_schema_version) + float(parsed_ends_at) + float(parsed_version)


def scheduled_evaluation_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_scheduled_evaluation_entry_code(code: str) -> str:
    """Puts a scheduled evaluation entry code in its canonical SEE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEE-"):
        return clean
    return f"SEE-{clean.replace(' ', '-')}"


def scheduled_evaluation_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82295.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82295.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_evaluation_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_feature_view_records_for_entry(items: list[RollingFeatureViewRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_scheduled_evaluation_entries_from_record(
    items: list[RollingFeatureViewRecord],
) -> list[ScheduledEvaluationEntry]:
    out: list[ScheduledEvaluationEntry] = []
    for item in items:
        derived = new_scheduled_evaluation_entry(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_scheduled_evaluation_entry(item: ScheduledEvaluationEntry) -> str:
    return normalize_fallback_feature_view_manifest_code(item.code)
