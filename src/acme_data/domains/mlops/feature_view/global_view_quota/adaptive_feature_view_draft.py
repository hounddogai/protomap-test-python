"""Adaptive feature view drafts: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveFeatureViewDraftStatus(StrEnum):
    """Where a adaptive feature view draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveFeatureViewDraft:
    """The record of a adaptive feature view draft and its current status."""

    code: str
    title: str
    null_ratio: float
    schema_version: int
    dataset_id: str
    threshold: float
    country: str
    priority: int
    job_id: str
    duration_minutes: int
    source: str
    status: AdaptiveFeatureViewDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveFeatureViewDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveFeatureViewDraftStatus) -> bool:
        match self.status:
            case AdaptiveFeatureViewDraftStatus.PLANNED:
                match next_:
                    case AdaptiveFeatureViewDraftStatus.SCHEDULED | AdaptiveFeatureViewDraftStatus.IN_PROGRESS:
                        return True
                return False
            case AdaptiveFeatureViewDraftStatus.SCHEDULED:
                match next_:
                    case AdaptiveFeatureViewDraftStatus.IN_PROGRESS:
                        return True
                return False
            case AdaptiveFeatureViewDraftStatus.IN_PROGRESS:
                return next_ == AdaptiveFeatureViewDraftStatus.CANCELLED
            case AdaptiveFeatureViewDraftStatus.COMPLETED:
                return next_ == AdaptiveFeatureViewDraftStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveFeatureViewDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive feature view draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.duration_minutes) - self.null_ratio, 2)

    def copy(self) -> AdaptiveFeatureViewDraft:
        return AdaptiveFeatureViewDraft(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            schema_version=self.schema_version,
            dataset_id=self.dataset_id,
            threshold=self.threshold,
            country=self.country,
            priority=self.priority,
            job_id=self.job_id,
            duration_minutes=self.duration_minutes,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_feature_view_draft(code: str, title: str) -> AdaptiveFeatureViewDraft:
    """Starts a adaptive feature view draft in status planned."""
    return AdaptiveFeatureViewDraft(
        code=code,
        title=title,
        null_ratio=0.0,
        schema_version=0,
        dataset_id="",
        threshold=0.0,
        country="",
        priority=0,
        job_id="",
        duration_minutes=0,
        source="",
        status=AdaptiveFeatureViewDraftStatus.PLANNED,
    )


class AdaptiveFeatureViewDraftRule(Protocol):
    """A rule a adaptive feature view draft must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveFeatureViewDraft) -> list[str]: ...


@dataclass
class AdaptiveFeatureViewDraftSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveFeatureViewDraft) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveFeatureViewDraftNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveFeatureViewDraft) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveFeatureViewDraftCountryLengthRule:
    max_length: int

    def check(self, item: AdaptiveFeatureViewDraft) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveFeatureViewDraftCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveFeatureViewDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveFeatureViewDraftTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveFeatureViewDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveFeatureViewDraftRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveFeatureViewDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveFeatureViewDraftValidator:
    """Runs every rule of a adaptive feature view draft."""

    rules: list[AdaptiveFeatureViewDraftRule]

    def validate(self, item: AdaptiveFeatureViewDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveFeatureViewDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveFeatureViewDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_feature_view_draft_validator() -> AdaptiveFeatureViewDraftValidator:
    return AdaptiveFeatureViewDraftValidator(
        rules=[AdaptiveFeatureViewDraftSchemaVersionRangeRule(min=120, max=86400), AdaptiveFeatureViewDraftNullRatioRangeRule(min=5.8, max=2324.6), AdaptiveFeatureViewDraftCountryLengthRule(max_length=16), AdaptiveFeatureViewDraftCodeLengthRule(max_length=32), AdaptiveFeatureViewDraftTitleLengthRule(max_length=64), AdaptiveFeatureViewDraftRequiredCodeRule(message="adaptive feature view draft needs a value")],
    )


class AdaptiveFeatureViewDraftFactor(Protocol):
    """One step of the adaptive feature view draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveFeatureViewDraft, value: float) -> float: ...


@dataclass
class RoundingAdaptiveFeatureViewDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveFeatureViewDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveFeatureViewDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveFeatureViewDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveFeatureViewDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveFeatureViewDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveFeatureViewDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveFeatureViewDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveFeatureViewDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveFeatureViewDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveFeatureViewDraftEngine:
    """Runs the adaptive feature view draft steps in order and keeps a trace of each."""

    steps: list[AdaptiveFeatureViewDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveFeatureViewDraft) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveFeatureViewDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_feature_view_draft_engine(flags: Registry) -> AdaptiveFeatureViewDraftEngine:
    return AdaptiveFeatureViewDraftEngine(
        steps=[RoundingAdaptiveFeatureViewDraftAdjuster(step=0.05), FlaggedAdaptiveFeatureViewDraftAdjuster(flags=flags, flag="adaptive-feature-view-draft-default", percent=9.3), CapAdaptiveFeatureViewDraftAdjuster(cap=23670.0), TieredAdaptiveFeatureViewDraftAdjuster(bounds=[1333.0, 2280.0, 4206.0, 5464.0], rates=[1.11, 1.04, 0.9, 0.92]), PercentAdaptiveFeatureViewDraftAdjuster(percent=6.6)],
        trace=[],
        floor=0.4,
        ceiling=70306.9,
    )


@dataclass
class AdaptiveFeatureViewDraftView:
    """How screens and exports show a adaptive feature view draft."""

    code: str
    title: str
    null_ratio: str
    schema_version_text: str
    dataset_id: str
    threshold_text: str
    country: str
    priority: str
    job_id: str
    duration_minutes_text: str
    source: str
    status_label: str


def to_adaptive_feature_view_draft_view(item: AdaptiveFeatureViewDraft) -> AdaptiveFeatureViewDraftView:
    return AdaptiveFeatureViewDraftView(
        code=item.code,
        title=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        schema_version_text=str(item.schema_version),
        dataset_id=item.dataset_id,
        threshold_text=format(item.threshold, ".2f"),
        country=item.country,
        priority=str(item.priority),
        job_id=item.job_id,
        duration_minutes_text=str(item.duration_minutes),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_feature_view_draft_views(
    items: list[AdaptiveFeatureViewDraft],
) -> list[AdaptiveFeatureViewDraftView]:
    views: list[AdaptiveFeatureViewDraftView] = []
    for item in items:
        views.append(to_adaptive_feature_view_draft_view(item))
    return views


def sum_adaptive_feature_view_draft_view(view: AdaptiveFeatureViewDraftView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_schema_version = int(view.schema_version_text)
    parsed_threshold = float(view.threshold_text)
    return parsed_null_ratio + float(parsed_schema_version) + parsed_threshold


@dataclass
class AdaptiveFeatureViewDraftReport:
    """Totals of adaptive feature view drafts by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_adaptive_feature_view_draft_report(
    title: str,
    items: list[AdaptiveFeatureViewDraft],
    clock: Clock,
) -> AdaptiveFeatureViewDraftReport:
    groups: dict[str, list[AdaptiveFeatureViewDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveFeatureViewDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return AdaptiveFeatureViewDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_adaptive_feature_view_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_feature_view_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
