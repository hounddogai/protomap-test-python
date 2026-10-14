"""Capped feature view bundles: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedFeatureViewBundleStatus(StrEnum):
    """Where a capped feature view bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedFeatureViewBundle:
    """The record of a capped feature view bundle and its current status."""

    code: str
    label: str
    starts_at: int
    country: str
    currency: str
    threshold: float
    column: str
    region: str
    freshness_hours: int
    name: str
    status: CappedFeatureViewBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedFeatureViewBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedFeatureViewBundleStatus) -> bool:
        match self.status:
            case CappedFeatureViewBundleStatus.CREATED:
                return next_ == CappedFeatureViewBundleStatus.PUBLISHED
            case CappedFeatureViewBundleStatus.VALIDATED:
                return next_ == CappedFeatureViewBundleStatus.PUBLISHED
            case CappedFeatureViewBundleStatus.PUBLISHED:
                return next_ == CappedFeatureViewBundleStatus.RETIRED
        return False

    def move_to(self, next_: CappedFeatureViewBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped feature view bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'capped feature view bundle'} {self.code}"

    def projected_total(self) -> float:
        return round(self.threshold - float(self.freshness_hours), 2)

    def copy(self) -> CappedFeatureViewBundle:
        return CappedFeatureViewBundle(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            country=self.country,
            currency=self.currency,
            threshold=self.threshold,
            column=self.column,
            region=self.region,
            freshness_hours=self.freshness_hours,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_feature_view_bundle(code: str, label: str) -> CappedFeatureViewBundle:
    """Starts a capped feature view bundle in status created."""
    return CappedFeatureViewBundle(
        code=code,
        label=label,
        starts_at=0,
        country="",
        currency="",
        threshold=0.0,
        column="",
        region="",
        freshness_hours=0,
        name="",
        status=CappedFeatureViewBundleStatus.CREATED,
    )


class CappedFeatureViewBundleRule(Protocol):
    """A rule a capped feature view bundle must pass. Check returns its problems, or none."""

    def check(self, item: CappedFeatureViewBundle) -> list[str]: ...


@dataclass
class CappedFeatureViewBundleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: CappedFeatureViewBundle) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedFeatureViewBundleLabelLengthRule:
    max_length: int

    def check(self, item: CappedFeatureViewBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedFeatureViewBundleCodePrefixRule:
    prefix: str

    def check(self, item: CappedFeatureViewBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedFeatureViewBundleValidator:
    """Runs every rule of a capped feature view bundle."""

    rules: list[CappedFeatureViewBundleRule]

    def validate(self, item: CappedFeatureViewBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedFeatureViewBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedFeatureViewBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_feature_view_bundle_validator() -> CappedFeatureViewBundleValidator:
    return CappedFeatureViewBundleValidator(
        rules=[CappedFeatureViewBundleThresholdRangeRule(min=3.4, max=4067.0), CappedFeatureViewBundleLabelLengthRule(max_length=16), CappedFeatureViewBundleCodePrefixRule(prefix="OPS")],
    )


@dataclass
class CappedFeatureViewBundleView:
    """How screens and exports show a capped feature view bundle."""

    code: str
    label: str
    starts_at_text: str
    country_text: str
    currency: str
    threshold: str
    column: str
    region: str
    freshness_hours: str
    name: str
    status_label: str


def to_capped_feature_view_bundle_view(item: CappedFeatureViewBundle) -> CappedFeatureViewBundleView:
    return CappedFeatureViewBundleView(
        code=item.code,
        label=truncate(item.label, 64),
        starts_at_text=str(item.starts_at),
        country_text=truncate(item.country, 80),
        currency=item.currency,
        threshold=format(item.threshold, ".2f"),
        column=item.column,
        region=item.region,
        freshness_hours=str(item.freshness_hours),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_capped_feature_view_bundle_views(items: list[CappedFeatureViewBundle]) -> list[CappedFeatureViewBundleView]:
    views: list[CappedFeatureViewBundleView] = []
    for item in items:
        views.append(to_capped_feature_view_bundle_view(item))
    return views


def sum_capped_feature_view_bundle_view(view: CappedFeatureViewBundleView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_threshold = float(view.threshold)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_starts_at) + parsed_threshold + float(parsed_freshness_hours)


@dataclass
class CappedFeatureViewBundleReport:
    """Totals of capped feature view bundles by country."""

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


def build_capped_feature_view_bundle_report(
    title: str,
    items: list[CappedFeatureViewBundle],
    clock: Clock,
) -> CappedFeatureViewBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedFeatureViewBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_capped_feature_view_bundle(score: float) -> str:
    """Names the band a capped feature view bundle score falls in."""
    if score < 69.4:
        return "watch"
    if score < 73.0:
        return "minimal"
    return "low"


def probe_capped_feature_view_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-feature-view-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_feature_view_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67000.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67000.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_capped_feature_view_bundle_code(code: str) -> str:
    """Puts a capped feature view bundle code in its canonical CFVB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CFVB-"):
        return clean
    return f"CFVB-{clean.replace(' ', '-')}"
