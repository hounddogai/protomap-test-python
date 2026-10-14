"""Seasonal cache entry quotas: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.batch.dimension_manifest import (
    DimensionManifest,
    classify_dimension_manifest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalCacheEntryQuotaStatus(StrEnum):
    """Where a seasonal cache entry quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalCacheEntryQuota:
    """One seasonal cache entry quota, with what the planners need to act on it."""

    code: str
    label: str
    locale: str
    row_count: int
    grace_days: int
    revision: int
    amount: float
    priority: int
    model_id: str
    freshness_hours: int
    status: SeasonalCacheEntryQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCacheEntryQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCacheEntryQuotaStatus) -> bool:
        match self.status:
            case SeasonalCacheEntryQuotaStatus.CREATED:
                return next_ == SeasonalCacheEntryQuotaStatus.PUBLISHED or next_ == SeasonalCacheEntryQuotaStatus.RETIRED
            case SeasonalCacheEntryQuotaStatus.VALIDATED:
                return next_ == SeasonalCacheEntryQuotaStatus.PUBLISHED
            case SeasonalCacheEntryQuotaStatus.PUBLISHED:
                return next_ == SeasonalCacheEntryQuotaStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalCacheEntryQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cache entry quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.row_count) * float(self.priority), 2)

    def copy(self) -> SeasonalCacheEntryQuota:
        return SeasonalCacheEntryQuota(
            code=self.code,
            label=self.label,
            locale=self.locale,
            row_count=self.row_count,
            grace_days=self.grace_days,
            revision=self.revision,
            amount=self.amount,
            priority=self.priority,
            model_id=self.model_id,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_cache_entry_quota(code: str, label: str) -> SeasonalCacheEntryQuota:
    """Starts a seasonal cache entry quota in status created."""
    return SeasonalCacheEntryQuota(
        code=code,
        label=label,
        locale="",
        row_count=0,
        grace_days=0,
        revision=0,
        amount=0.0,
        priority=0,
        model_id="",
        freshness_hours=0,
        status=SeasonalCacheEntryQuotaStatus.CREATED,
    )


class SeasonalCacheEntryQuotaRule(Protocol):
    """A rule a seasonal cache entry quota must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCacheEntryQuota) -> list[str]: ...


@dataclass
class SeasonalCacheEntryQuotaRequiredModelIdRule:
    message: str

    def check(self, item: SeasonalCacheEntryQuota) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCacheEntryQuotaLocaleLengthRule:
    max_length: int

    def check(self, item: SeasonalCacheEntryQuota) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCacheEntryQuotaAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SeasonalCacheEntryQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class SeasonalCacheEntryQuotaGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalCacheEntryQuota) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalCacheEntryQuotaRequiredCodeRule:
    message: str

    def check(self, item: SeasonalCacheEntryQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCacheEntryQuotaValidator:
    """Runs every rule of a seasonal cache entry quota."""

    rules: list[SeasonalCacheEntryQuotaRule]

    def validate(self, item: SeasonalCacheEntryQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalCacheEntryQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCacheEntryQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_cache_entry_quota_validator() -> SeasonalCacheEntryQuotaValidator:
    return SeasonalCacheEntryQuotaValidator(
        rules=[SeasonalCacheEntryQuotaRequiredModelIdRule(message="seasonal cache entry quota needs a value"), SeasonalCacheEntryQuotaLocaleLengthRule(max_length=120), SeasonalCacheEntryQuotaAllowedLabelRule(allowed=["regional", "primary", "legacy"]), SeasonalCacheEntryQuotaGraceDaysRangeRule(min=32, max=3600), SeasonalCacheEntryQuotaRequiredCodeRule(message="seasonal cache entry quota needs a value")],
    )


class SeasonalCacheEntryQuotaAdjuster(Protocol):
    """One step of the seasonal cache entry quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalCacheEntryQuota, value: float) -> float: ...


@dataclass
class LocaleSeasonalCacheEntryQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: SeasonalCacheEntryQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalCacheEntryQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalCacheEntryQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalCacheEntryQuotaAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: SeasonalCacheEntryQuota, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CapSeasonalCacheEntryQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalCacheEntryQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalCacheEntryQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalCacheEntryQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalCacheEntryQuotaEngine:
    """Runs the seasonal cache entry quota steps in order and keeps a trace of each."""

    steps: list[SeasonalCacheEntryQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalCacheEntryQuota) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[SeasonalCacheEntryQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_cache_entry_quota_engine(flags: Registry) -> SeasonalCacheEntryQuotaEngine:
    return SeasonalCacheEntryQuotaEngine(
        steps=[LocaleSeasonalCacheEntryQuotaAdjuster(factors={"south": 1.07, "north": 1.27}), FlaggedSeasonalCacheEntryQuotaAdjuster(flags=flags, flag="seasonal-cache-entry-quota-weighted", percent=8.9), SeasonalCacheEntryQuotaAmountOffsetAdjuster(weight=1.64), CapSeasonalCacheEntryQuotaAdjuster(cap=31771.0), TieredSeasonalCacheEntryQuotaAdjuster(bounds=[4038.0, 5472.0, 5699.0, 7517.0], rates=[1.05, 0.98, 1.14, 1.09])],
        trace=[],
        floor=3.4,
        ceiling=30133.7,
    )


@dataclass
class SeasonalCacheEntryQuotaView:
    """How screens and exports show a seasonal cache entry quota."""

    code_text: str
    label: str
    locale: str
    row_count_text: str
    grace_days: str
    revision: str
    amount: str
    priority: str
    model_id_text: str
    freshness_hours: str
    status_label: str


def to_seasonal_cache_entry_quota_view(item: SeasonalCacheEntryQuota) -> SeasonalCacheEntryQuotaView:
    return SeasonalCacheEntryQuotaView(
        code_text=truncate(item.code, 64),
        label=truncate(item.label, 64),
        locale=item.locale,
        row_count_text=str(item.row_count),
        grace_days=str(item.grace_days),
        revision=str(item.revision),
        amount=format(item.amount, ".2f"),
        priority=str(item.priority),
        model_id_text=item.model_id,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_cache_entry_quota_views(items: list[SeasonalCacheEntryQuota]) -> list[SeasonalCacheEntryQuotaView]:
    views: list[SeasonalCacheEntryQuotaView] = []
    for item in items:
        views.append(to_seasonal_cache_entry_quota_view(item))
    return views


def sum_seasonal_cache_entry_quota_view(view: SeasonalCacheEntryQuotaView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_grace_days = int(view.grace_days)
    parsed_revision = int(view.revision)
    return float(parsed_row_count) + float(parsed_grace_days) + float(parsed_revision)


@dataclass
class SeasonalCacheEntryQuotaReport:
    """Totals of seasonal cache entry quotas by locale."""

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


def build_seasonal_cache_entry_quota_report(
    title: str,
    items: list[SeasonalCacheEntryQuota],
    clock: Clock,
) -> SeasonalCacheEntryQuotaReport:
    groups: dict[str, list[SeasonalCacheEntryQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalCacheEntryQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return SeasonalCacheEntryQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_cache_entry_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_seasonal_cache_entry_quota(score: float) -> str:
    """Names the band a seasonal cache entry quota score falls in."""
    if score < 40.7:
        return "watch"
    if score < 74.0:
        return "medium"
    if score < 81.8:
        return "elevated"
    if score < 95.2:
        return "minimal"
    return "critical"


def seasonal_cache_entry_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def seasonal_cache_entry_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_dimension_manifests_for_quota(items: list[DimensionManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_seasonal_cache_entry_quotas_from_manifest(
    items: list[DimensionManifest],
) -> list[SeasonalCacheEntryQuota]:
    out: list[SeasonalCacheEntryQuota] = []
    for item in items:
        derived = new_seasonal_cache_entry_quota(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_seasonal_cache_entry_quota_extra(item: SeasonalCacheEntryQuota) -> str:
    return classify_dimension_manifest(item.weighted_total())
