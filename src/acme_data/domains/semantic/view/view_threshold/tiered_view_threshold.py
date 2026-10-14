"""Tiered view thresholds: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.quota.default_cache_entry_rollup import (
    DefaultCacheEntryRollup,
    default_cache_entry_rollup_weight,
)
from acme_data.domains.semantic.join_path.path_template.batched_join_path_schedule import (
    batched_join_path_schedule_weight,
)
from acme_data.domains.semantic.join_path.path_template.fallback_join_path_template import FallbackJoinPathTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredViewThresholdStatus(StrEnum):
    """Where a tiered view threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredViewThreshold:
    """One tiered view threshold, with what the planners need to act on it."""

    code: str
    label: str
    locale: str
    title: str
    version: int
    feature_name: str
    status: TieredViewThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredViewThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredViewThresholdStatus) -> bool:
        match self.status:
            case TieredViewThresholdStatus.CREATED:
                match next_:
                    case TieredViewThresholdStatus.VALIDATED | TieredViewThresholdStatus.PUBLISHED:
                        return True
                return False
            case TieredViewThresholdStatus.VALIDATED:
                return next_ == TieredViewThresholdStatus.PUBLISHED
            case TieredViewThresholdStatus.PUBLISHED:
                return next_ == TieredViewThresholdStatus.RETIRED
        return False

    def move_to(self, next_: TieredViewThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered view threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> TieredViewThreshold:
        return TieredViewThreshold(
            code=self.code,
            label=self.label,
            locale=self.locale,
            title=self.title,
            version=self.version,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_view_threshold(code: str, label: str) -> TieredViewThreshold:
    """Starts a tiered view threshold in status created."""
    return TieredViewThreshold(
        code=code,
        label=label,
        locale="",
        title="",
        version=0,
        feature_name="",
        status=TieredViewThresholdStatus.CREATED,
    )


class TieredViewThresholdRule(Protocol):
    """A rule a tiered view threshold must pass. Check returns its problems, or none."""

    def check(self, item: TieredViewThreshold) -> list[str]: ...


@dataclass
class TieredViewThresholdRequiredLabelRule:
    message: str

    def check(self, item: TieredViewThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredViewThresholdLocaleLengthRule:
    max_length: int

    def check(self, item: TieredViewThreshold) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewThresholdRequiredCodeRule:
    message: str

    def check(self, item: TieredViewThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredViewThresholdCodeLengthRule:
    max_length: int

    def check(self, item: TieredViewThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewThresholdTitleLengthRule:
    max_length: int

    def check(self, item: TieredViewThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewThresholdValidator:
    """Runs every rule of a tiered view threshold."""

    rules: list[TieredViewThresholdRule]

    def validate(self, item: TieredViewThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredViewThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredViewThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_view_threshold_validator() -> TieredViewThresholdValidator:
    return TieredViewThresholdValidator(
        rules=[TieredViewThresholdRequiredLabelRule(message="tiered view threshold needs an entry"), TieredViewThresholdLocaleLengthRule(max_length=255), TieredViewThresholdRequiredCodeRule(message="tiered view threshold needs an entry"), TieredViewThresholdCodeLengthRule(max_length=255), TieredViewThresholdTitleLengthRule(max_length=80)],
    )


@dataclass
class TieredViewThresholdReport:
    """Totals of tiered view thresholds by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_tiered_view_threshold_report(
    title: str,
    items: list[TieredViewThreshold],
    clock: Clock,
) -> TieredViewThresholdReport:
    groups: dict[str, list[TieredViewThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredViewThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TieredViewThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_view_threshold(score: float) -> str:
    """Names the band a tiered view threshold score falls in."""
    if score < 5.5:
        return "low"
    if score < 45.2:
        return "medium"
    if score < 95.7:
        return "elevated"
    return "high"


def tiered_view_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_view_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64608.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64608.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_tiered_view_threshold_code(code: str) -> str:
    """Puts a tiered view threshold code in its canonical TVT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TVT-"):
        return clean
    return f"TVT-{clean.replace(' ', '-')}"


def summarize_default_cache_entry_rollups_for_threshold(items: list[DefaultCacheEntryRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_tiered_view_thresholds_from_rollup(items: list[DefaultCacheEntryRollup]) -> list[TieredViewThreshold]:
    out: list[TieredViewThreshold] = []
    for item in items:
        derived = new_tiered_view_threshold(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_tiered_view_threshold(item: TieredViewThreshold) -> float:
    return default_cache_entry_rollup_weight(6, True)


def summarize_fallback_join_path_templates_for_threshold(items: list[FallbackJoinPathTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_tiered_view_thresholds_from_template(items: list[FallbackJoinPathTemplate]) -> list[TieredViewThreshold]:
    out: list[TieredViewThreshold] = []
    for item in items:
        derived = new_tiered_view_threshold(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_tiered_view_threshold(item: TieredViewThreshold) -> float:
    return batched_join_path_schedule_weight(5, True)
