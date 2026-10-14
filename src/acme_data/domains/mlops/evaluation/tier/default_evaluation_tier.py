"""Default evaluation tiers: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.targets.deployment_entry import deployment_entry_weight
from acme_data.domains.mlops.deployment.targets.deployment_notice import DeploymentNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultEvaluationTierStatus(StrEnum):
    """Where a default evaluation tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultEvaluationTier:
    """A default evaluation tier as the evaluation team keeps it."""

    code: str
    title: str
    retries: int
    starts_at: int
    ratio: float
    created_at: int
    discount: float
    summary: str
    cost: float
    phone: str
    maximum: float
    status: DefaultEvaluationTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultEvaluationTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultEvaluationTierStatus) -> bool:
        match self.status:
            case DefaultEvaluationTierStatus.PLANNED:
                return next_ == DefaultEvaluationTierStatus.IN_PROGRESS
            case DefaultEvaluationTierStatus.SCHEDULED:
                match next_:
                    case DefaultEvaluationTierStatus.IN_PROGRESS:
                        return True
                return False
            case DefaultEvaluationTierStatus.IN_PROGRESS:
                match next_:
                    case DefaultEvaluationTierStatus.COMPLETED:
                        return True
                return False
            case DefaultEvaluationTierStatus.COMPLETED:
                match next_:
                    case DefaultEvaluationTierStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultEvaluationTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default evaluation tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'default evaluation tier'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.starts_at) * self.cost, 2)

    def copy(self) -> DefaultEvaluationTier:
        return DefaultEvaluationTier(
            code=self.code,
            title=self.title,
            retries=self.retries,
            starts_at=self.starts_at,
            ratio=self.ratio,
            created_at=self.created_at,
            discount=self.discount,
            summary=self.summary,
            cost=self.cost,
            phone=self.phone,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_evaluation_tier(code: str, title: str) -> DefaultEvaluationTier:
    """Starts a default evaluation tier in status planned."""
    return DefaultEvaluationTier(
        code=code,
        title=title,
        retries=0,
        starts_at=0,
        ratio=0.0,
        created_at=0,
        discount=0.0,
        summary="",
        cost=0.0,
        phone="",
        maximum=0.0,
        status=DefaultEvaluationTierStatus.PLANNED,
    )


class DefaultEvaluationTierRule(Protocol):
    """A rule a default evaluation tier must pass. Check returns its problems, or none."""

    def check(self, item: DefaultEvaluationTier) -> list[str]: ...


@dataclass
class DefaultEvaluationTierRetriesRangeRule:
    min: int
    max: int

    def check(self, item: DefaultEvaluationTier) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class DefaultEvaluationTierRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultEvaluationTier) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultEvaluationTierRequiredSummaryRule:
    message: str

    def check(self, item: DefaultEvaluationTier) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultEvaluationTierAllowedTitleRule:
    allowed: list[str]

    def check(self, item: DefaultEvaluationTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class DefaultEvaluationTierRequiredPhoneRule:
    message: str

    def check(self, item: DefaultEvaluationTier) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultEvaluationTierSummaryLengthRule:
    max_length: int

    def check(self, item: DefaultEvaluationTier) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultEvaluationTierValidator:
    """Runs every rule of a default evaluation tier."""

    rules: list[DefaultEvaluationTierRule]

    def validate(self, item: DefaultEvaluationTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultEvaluationTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultEvaluationTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_evaluation_tier_validator() -> DefaultEvaluationTierValidator:
    return DefaultEvaluationTierValidator(
        rules=[DefaultEvaluationTierRetriesRangeRule(min=32, max=1000), DefaultEvaluationTierRatioRangeRule(min=6.5, max=2394.5), DefaultEvaluationTierRequiredSummaryRule(message="default evaluation tier needs a value"), DefaultEvaluationTierAllowedTitleRule(allowed=["manual", "adaptive"]), DefaultEvaluationTierRequiredPhoneRule(message="default evaluation tier needs an entry"), DefaultEvaluationTierSummaryLengthRule(max_length=32)],
    )


@dataclass
class DefaultEvaluationTierView:
    """How screens and exports show a default evaluation tier."""

    code_text: str
    title: str
    retries: str
    starts_at: str
    ratio_text: str
    created_at: str
    discount: str
    summary: str
    cost: str
    phone: str
    maximum: str
    status_label: str


def to_default_evaluation_tier_view(item: DefaultEvaluationTier) -> DefaultEvaluationTierView:
    return DefaultEvaluationTierView(
        code_text=item.code,
        title=truncate(item.title, 80),
        retries=str(item.retries),
        starts_at=str(item.starts_at),
        ratio_text=format(item.ratio, ".2f"),
        created_at=str(item.created_at),
        discount=format(item.discount, ".2f"),
        summary=truncate(item.summary, 64),
        cost=format(item.cost, ".2f"),
        phone=truncate(item.phone, 80),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_evaluation_tier_views(items: list[DefaultEvaluationTier]) -> list[DefaultEvaluationTierView]:
    views: list[DefaultEvaluationTierView] = []
    for item in items:
        views.append(to_default_evaluation_tier_view(item))
    return views


def sum_default_evaluation_tier_view(view: DefaultEvaluationTierView) -> float:
    parsed_retries = int(view.retries)
    parsed_starts_at = int(view.starts_at)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_retries) + float(parsed_starts_at) + parsed_ratio


@dataclass
class DefaultEvaluationTierReport:
    """Totals of default evaluation tiers by title."""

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


def build_default_evaluation_tier_report(
    title: str,
    items: list[DefaultEvaluationTier],
    clock: Clock,
) -> DefaultEvaluationTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultEvaluationTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_evaluation_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_evaluation_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-evaluation-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_deployment_notices_for_tier(items: list[DeploymentNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_evaluation_tiers_from_notice(items: list[DeploymentNotice]) -> list[DefaultEvaluationTier]:
    out: list[DefaultEvaluationTier] = []
    for item in items:
        derived = new_default_evaluation_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_default_evaluation_tier(item: DefaultEvaluationTier) -> float:
    return deployment_entry_weight(4, True)
