"""Tiered parameter overrides: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.quota.rolling_cell_run_group import classify_rolling_cell_run_group
from acme_data.domains.notebooks.cell_run.quota.scheduled_cell_run_quota import ScheduledCellRunQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredParameterOverrideStatus(StrEnum):
    """Where a tiered parameter override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredParameterOverride:
    """A tiered parameter override. Its code is unique within a tenant."""

    code: str
    title: str
    score: float
    source: str
    capacity: int
    category: str
    status: TieredParameterOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredParameterOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredParameterOverrideStatus) -> bool:
        match self.status:
            case TieredParameterOverrideStatus.OPEN:
                return next_ == TieredParameterOverrideStatus.IN_REVIEW or next_ == TieredParameterOverrideStatus.REOPENED
            case TieredParameterOverrideStatus.IN_REVIEW:
                return next_ == TieredParameterOverrideStatus.RESOLVED
            case TieredParameterOverrideStatus.RESOLVED:
                return next_ == TieredParameterOverrideStatus.REOPENED or next_ == TieredParameterOverrideStatus.ARCHIVED
            case TieredParameterOverrideStatus.REOPENED:
                match next_:
                    case TieredParameterOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredParameterOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered parameter override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered parameter override'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.capacity) - self.score, 2)

    def copy(self) -> TieredParameterOverride:
        return TieredParameterOverride(
            code=self.code,
            title=self.title,
            score=self.score,
            source=self.source,
            capacity=self.capacity,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_parameter_override(code: str, title: str) -> TieredParameterOverride:
    """Starts a tiered parameter override in status open."""
    return TieredParameterOverride(
        code=code,
        title=title,
        score=0.0,
        source="",
        capacity=0,
        category="",
        status=TieredParameterOverrideStatus.OPEN,
    )


class TieredParameterOverrideRule(Protocol):
    """A rule a tiered parameter override must pass. Check returns its problems, or none."""

    def check(self, item: TieredParameterOverride) -> list[str]: ...


@dataclass
class TieredParameterOverrideCategoryLengthRule:
    max_length: int

    def check(self, item: TieredParameterOverride) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredParameterOverrideSourceLengthRule:
    max_length: int

    def check(self, item: TieredParameterOverride) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredParameterOverrideRequiredCodeRule:
    message: str

    def check(self, item: TieredParameterOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredParameterOverrideCapacityRangeRule:
    min: int
    max: int

    def check(self, item: TieredParameterOverride) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class TieredParameterOverrideRequiredSourceRule:
    message: str

    def check(self, item: TieredParameterOverride) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredParameterOverrideRequiredTitleRule:
    message: str

    def check(self, item: TieredParameterOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredParameterOverrideValidator:
    """Runs every rule of a tiered parameter override."""

    rules: list[TieredParameterOverrideRule]

    def validate(self, item: TieredParameterOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredParameterOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredParameterOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_parameter_override_validator() -> TieredParameterOverrideValidator:
    return TieredParameterOverrideValidator(
        rules=[TieredParameterOverrideCategoryLengthRule(max_length=86400), TieredParameterOverrideSourceLengthRule(max_length=16), TieredParameterOverrideRequiredCodeRule(message="tiered parameter override needs a value"), TieredParameterOverrideCapacityRangeRule(min=16, max=1000), TieredParameterOverrideRequiredSourceRule(message="tiered parameter override needs a value"), TieredParameterOverrideRequiredTitleRule(message="tiered parameter override needs a value")],
    )


@dataclass
class TieredParameterOverrideView:
    """How screens and exports show a tiered parameter override."""

    code_text: str
    title_text: str
    score: str
    source: str
    capacity: str
    category: str
    status_label: str


def to_tiered_parameter_override_view(item: TieredParameterOverride) -> TieredParameterOverrideView:
    return TieredParameterOverrideView(
        code_text=item.code,
        title_text=item.title,
        score=format(item.score, ".2f"),
        source=truncate(item.source, 120),
        capacity=str(item.capacity),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_parameter_override_views(items: list[TieredParameterOverride]) -> list[TieredParameterOverrideView]:
    views: list[TieredParameterOverrideView] = []
    for item in items:
        views.append(to_tiered_parameter_override_view(item))
    return views


def sum_tiered_parameter_override_view(view: TieredParameterOverrideView) -> float:
    parsed_score = float(view.score)
    parsed_capacity = int(view.capacity)
    return parsed_score + float(parsed_capacity)


@dataclass
class TieredParameterOverrideReport:
    """Totals of tiered parameter overrides by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_tiered_parameter_override_report(
    title: str,
    items: list[TieredParameterOverride],
    clock: Clock,
) -> TieredParameterOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredParameterOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_tiered_parameter_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-parameter-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_parameter_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def tiered_parameter_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94313.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94313.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_parameter_override(score: float) -> str:
    """Names the band a tiered parameter override score falls in."""
    if score < 24.2:
        return "minimal"
    if score < 76.1:
        return "watch"
    if score < 95.0:
        return "critical"
    if score < 98.4:
        return "high"
    return "medium"


def summarize_scheduled_cell_run_quotas_for_override(items: list[ScheduledCellRunQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_tiered_parameter_overrides_from_quota(
    items: list[ScheduledCellRunQuota],
) -> list[TieredParameterOverride]:
    out: list[TieredParameterOverride] = []
    for item in items:
        derived = new_tiered_parameter_override(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_tiered_parameter_override(item: TieredParameterOverride) -> str:
    return classify_rolling_cell_run_group(item.effective_value())
