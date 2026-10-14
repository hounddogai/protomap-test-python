"""Legacy feature view baselines: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.snapshot.fallback_shadow_mapping import FallbackShadowMapping
from acme_data.domains.mlops.shadow.snapshot.primary_shadow_tier import normalize_primary_shadow_tier_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyFeatureViewBaselineStatus(StrEnum):
    """Where a legacy feature view baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyFeatureViewBaseline:
    """A legacy feature view baseline as the feature view team keeps it."""

    code: str
    label: str
    retries: int
    approved: bool
    description: str
    status: LegacyFeatureViewBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyFeatureViewBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyFeatureViewBaselineStatus) -> bool:
        match self.status:
            case LegacyFeatureViewBaselineStatus.CREATED:
                match next_:
                    case LegacyFeatureViewBaselineStatus.VALIDATED | LegacyFeatureViewBaselineStatus.RETIRED:
                        return True
                return False
            case LegacyFeatureViewBaselineStatus.VALIDATED:
                return next_ == LegacyFeatureViewBaselineStatus.PUBLISHED
            case LegacyFeatureViewBaselineStatus.PUBLISHED:
                match next_:
                    case LegacyFeatureViewBaselineStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyFeatureViewBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy feature view baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy feature view baseline'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> LegacyFeatureViewBaseline:
        return LegacyFeatureViewBaseline(
            code=self.code,
            label=self.label,
            retries=self.retries,
            approved=self.approved,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_feature_view_baseline(code: str, label: str) -> LegacyFeatureViewBaseline:
    """Starts a legacy feature view baseline in status created."""
    return LegacyFeatureViewBaseline(
        code=code,
        label=label,
        retries=0,
        approved=False,
        description="",
        status=LegacyFeatureViewBaselineStatus.CREATED,
    )


class LegacyFeatureViewBaselineRule(Protocol):
    """A rule a legacy feature view baseline must pass. Check returns its problems, or none."""

    def check(self, item: LegacyFeatureViewBaseline) -> list[str]: ...


@dataclass
class LegacyFeatureViewBaselineCodePrefixRule:
    prefix: str

    def check(self, item: LegacyFeatureViewBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyFeatureViewBaselineRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyFeatureViewBaseline) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class LegacyFeatureViewBaselineCodeLengthRule:
    max_length: int

    def check(self, item: LegacyFeatureViewBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyFeatureViewBaselineAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyFeatureViewBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class LegacyFeatureViewBaselineValidator:
    """Runs every rule of a legacy feature view baseline."""

    rules: list[LegacyFeatureViewBaselineRule]

    def validate(self, item: LegacyFeatureViewBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyFeatureViewBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyFeatureViewBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_feature_view_baseline_validator() -> LegacyFeatureViewBaselineValidator:
    return LegacyFeatureViewBaselineValidator(
        rules=[LegacyFeatureViewBaselineCodePrefixRule(prefix="OPS"), LegacyFeatureViewBaselineRetriesRangeRule(min=80, max=120), LegacyFeatureViewBaselineCodeLengthRule(max_length=80), LegacyFeatureViewBaselineAllowedCodeRule(allowed=["default", "adaptive", "scheduled"])],
    )


@dataclass
class LegacyFeatureViewBaselineView:
    """How screens and exports show a legacy feature view baseline."""

    code_text: str
    label: str
    retries: str
    approved: str
    description: str
    status_label: str


def to_legacy_feature_view_baseline_view(item: LegacyFeatureViewBaseline) -> LegacyFeatureViewBaselineView:
    return LegacyFeatureViewBaselineView(
        code_text=item.code,
        label=item.label,
        retries=str(item.retries),
        approved=f"{item.approved}",
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_feature_view_baseline_views(
    items: list[LegacyFeatureViewBaseline],
) -> list[LegacyFeatureViewBaselineView]:
    views: list[LegacyFeatureViewBaselineView] = []
    for item in items:
        views.append(to_legacy_feature_view_baseline_view(item))
    return views


def sum_legacy_feature_view_baseline_view(view: LegacyFeatureViewBaselineView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class LegacyFeatureViewBaselineReport:
    """Totals of legacy feature view baselines by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_feature_view_baseline_report(
    title: str,
    items: list[LegacyFeatureViewBaseline],
    clock: Clock,
) -> LegacyFeatureViewBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyFeatureViewBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_legacy_feature_view_baseline(score: float) -> str:
    """Names the band a legacy feature view baseline score falls in."""
    if score < 88.6:
        return "minimal"
    if score < 96.3:
        return "low"
    return "medium"


def legacy_feature_view_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27098.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27098.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_shadow_mappings_for_baseline(items: list[FallbackShadowMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_legacy_feature_view_baselines_from_mapping(
    items: list[FallbackShadowMapping],
) -> list[LegacyFeatureViewBaseline]:
    out: list[LegacyFeatureViewBaseline] = []
    for item in items:
        derived = new_legacy_feature_view_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_legacy_feature_view_baseline(item: LegacyFeatureViewBaseline) -> str:
    return normalize_primary_shadow_tier_code(item.code)
