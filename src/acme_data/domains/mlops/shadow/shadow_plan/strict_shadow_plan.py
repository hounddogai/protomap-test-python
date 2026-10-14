"""Strict shadow plans: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.score.feature_view_ledger import normalize_feature_view_ledger_code
from acme_data.domains.mlops.feature_view.score.regional_feature_view_score import RegionalFeatureViewScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictShadowPlanStatus(StrEnum):
    """Where a strict shadow plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictShadowPlan:
    """The record of a strict shadow plan and its current status."""

    code: str
    title: str
    bytes_scanned: int
    reviewer: str
    freshness_hours: int
    weight: float
    batch_size: int
    status: StrictShadowPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictShadowPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictShadowPlanStatus) -> bool:
        match self.status:
            case StrictShadowPlanStatus.NEW:
                return next_ == StrictShadowPlanStatus.QUEUED
            case StrictShadowPlanStatus.QUEUED:
                match next_:
                    case StrictShadowPlanStatus.RUNNING:
                        return True
                return False
            case StrictShadowPlanStatus.RUNNING:
                return next_ == StrictShadowPlanStatus.DONE
            case StrictShadowPlanStatus.DONE:
                match next_:
                    case StrictShadowPlanStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictShadowPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict shadow plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.freshness_hours) - float(self.bytes_scanned), 2)

    def copy(self) -> StrictShadowPlan:
        return StrictShadowPlan(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            reviewer=self.reviewer,
            freshness_hours=self.freshness_hours,
            weight=self.weight,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_shadow_plan(code: str, title: str) -> StrictShadowPlan:
    """Starts a strict shadow plan in status new."""
    return StrictShadowPlan(
        code=code,
        title=title,
        bytes_scanned=0,
        reviewer="",
        freshness_hours=0,
        weight=0.0,
        batch_size=0,
        status=StrictShadowPlanStatus.NEW,
    )


class StrictShadowPlanRule(Protocol):
    """A rule a strict shadow plan must pass. Check returns its problems, or none."""

    def check(self, item: StrictShadowPlan) -> list[str]: ...


@dataclass
class StrictShadowPlanRequiredTitleRule:
    message: str

    def check(self, item: StrictShadowPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictShadowPlanTitleLengthRule:
    max_length: int

    def check(self, item: StrictShadowPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictShadowPlanBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: StrictShadowPlan) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class StrictShadowPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictShadowPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class StrictShadowPlanFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: StrictShadowPlan) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictShadowPlanReviewerLengthRule:
    max_length: int

    def check(self, item: StrictShadowPlan) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictShadowPlanValidator:
    """Runs every rule of a strict shadow plan."""

    rules: list[StrictShadowPlanRule]

    def validate(self, item: StrictShadowPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictShadowPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictShadowPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_shadow_plan_validator() -> StrictShadowPlanValidator:
    return StrictShadowPlanValidator(
        rules=[StrictShadowPlanRequiredTitleRule(message="strict shadow plan needs an entry"), StrictShadowPlanTitleLengthRule(max_length=120), StrictShadowPlanBytesScannedRangeRule(min=86400, max=86400), StrictShadowPlanAllowedCodeRule(allowed=["legacy"]), StrictShadowPlanFreshnessHoursRangeRule(min=255, max=3600), StrictShadowPlanReviewerLengthRule(max_length=120)],
    )


@dataclass
class StrictShadowPlanView:
    """How screens and exports show a strict shadow plan."""

    code_text: str
    title_text: str
    bytes_scanned: str
    reviewer: str
    freshness_hours_text: str
    weight: str
    batch_size_text: str
    status_label: str


def to_strict_shadow_plan_view(item: StrictShadowPlan) -> StrictShadowPlanView:
    return StrictShadowPlanView(
        code_text=item.code,
        title_text=item.title,
        bytes_scanned=str(item.bytes_scanned),
        reviewer=item.reviewer,
        freshness_hours_text=str(item.freshness_hours),
        weight=format(item.weight, ".2f"),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_strict_shadow_plan_views(items: list[StrictShadowPlan]) -> list[StrictShadowPlanView]:
    views: list[StrictShadowPlanView] = []
    for item in items:
        views.append(to_strict_shadow_plan_view(item))
    return views


def sum_strict_shadow_plan_view(view: StrictShadowPlanView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_weight = float(view.weight)
    return float(parsed_bytes_scanned) + float(parsed_freshness_hours) + parsed_weight


@dataclass
class StrictShadowPlanReport:
    """Totals of strict shadow plans by title."""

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


def build_strict_shadow_plan_report(
    title: str,
    items: list[StrictShadowPlan],
    clock: Clock,
) -> StrictShadowPlanReport:
    groups: dict[str, list[StrictShadowPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictShadowPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return StrictShadowPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_shadow_plan_code(code: str) -> str:
    """Puts a strict shadow plan code in its canonical SSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSP-"):
        return clean
    return f"SSP-{clean.replace(' ', '-')}"


def classify_strict_shadow_plan(score: float) -> str:
    """Names the band a strict shadow plan score falls in."""
    if score < 16.8:
        return "medium"
    if score < 18.7:
        return "minimal"
    if score < 43.0:
        return "high"
    if score < 99.9:
        return "ok"
    return "elevated"


def merge_strict_shadow_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_feature_view_scores_for_plan(items: list[RegionalFeatureViewScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_strict_shadow_plans_from_score(items: list[RegionalFeatureViewScore]) -> list[StrictShadowPlan]:
    out: list[StrictShadowPlan] = []
    for item in items:
        derived = new_strict_shadow_plan(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_strict_shadow_plan(item: StrictShadowPlan) -> str:
    return normalize_feature_view_ledger_code(item.code)
