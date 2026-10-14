"""Default retention plans: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.forecast.consent_audit import ConsentAudit, consent_audit_weight
from acme_data.domains.governance.purpose.agreement.seasonal_purpose_plan import (
    SeasonalPurposePlan,
    seasonal_purpose_plan_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultRetentionPlanStatus(StrEnum):
    """Where a default retention plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultRetentionPlan:
    """A default retention plan as the retention team keeps it."""

    code: str
    title: str
    freshness_hours: int
    score: float
    description: str
    reviewer: str
    ends_at: int
    discount: float
    active: bool
    owner_id: str
    watermark: int
    status: DefaultRetentionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultRetentionPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultRetentionPlanStatus) -> bool:
        match self.status:
            case DefaultRetentionPlanStatus.OPEN:
                return next_ == DefaultRetentionPlanStatus.RESOLVED
            case DefaultRetentionPlanStatus.IN_REVIEW:
                match next_:
                    case DefaultRetentionPlanStatus.RESOLVED | DefaultRetentionPlanStatus.ARCHIVED:
                        return True
                return False
            case DefaultRetentionPlanStatus.RESOLVED:
                return next_ == DefaultRetentionPlanStatus.REOPENED or next_ == DefaultRetentionPlanStatus.ARCHIVED
            case DefaultRetentionPlanStatus.REOPENED:
                match next_:
                    case DefaultRetentionPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultRetentionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default retention plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'default retention plan'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.score - self.discount, 2)

    def copy(self) -> DefaultRetentionPlan:
        return DefaultRetentionPlan(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            score=self.score,
            description=self.description,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            discount=self.discount,
            active=self.active,
            owner_id=self.owner_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_retention_plan(code: str, title: str) -> DefaultRetentionPlan:
    """Starts a default retention plan in status open."""
    return DefaultRetentionPlan(
        code=code,
        title=title,
        freshness_hours=0,
        score=0.0,
        description="",
        reviewer="",
        ends_at=0,
        discount=0.0,
        active=False,
        owner_id="",
        watermark=0,
        status=DefaultRetentionPlanStatus.OPEN,
    )


class DefaultRetentionPlanRule(Protocol):
    """A rule a default retention plan must pass. Check returns its problems, or none."""

    def check(self, item: DefaultRetentionPlan) -> list[str]: ...


@dataclass
class DefaultRetentionPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultRetentionPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class DefaultRetentionPlanFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: DefaultRetentionPlan) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultRetentionPlanRequiredReviewerRule:
    message: str

    def check(self, item: DefaultRetentionPlan) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRetentionPlanValidator:
    """Runs every rule of a default retention plan."""

    rules: list[DefaultRetentionPlanRule]

    def validate(self, item: DefaultRetentionPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultRetentionPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultRetentionPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_retention_plan_validator() -> DefaultRetentionPlanValidator:
    return DefaultRetentionPlanValidator(
        rules=[DefaultRetentionPlanAllowedCodeRule(allowed=["default", "fallback"]), DefaultRetentionPlanFreshnessHoursRangeRule(min=16, max=32), DefaultRetentionPlanRequiredReviewerRule(message="default retention plan needs this field")],
    )


class DefaultRetentionPlanStore(Protocol):
    """Keeps default retention plans by code."""

    def find(self, code: str) -> DefaultRetentionPlan | None: ...

    def save(self, item: DefaultRetentionPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultRetentionPlan]: ...


@dataclass
class MemoryDefaultRetentionPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultRetentionPlan]
    order: list[str]

    def find(self, code: str) -> DefaultRetentionPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultRetentionPlan) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[DefaultRetentionPlan]:
        out: list[DefaultRetentionPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_retention_plan_store() -> DefaultRetentionPlanStore:
    return MemoryDefaultRetentionPlanStore(items={}, order=[])


@dataclass
class CachedDefaultRetentionPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultRetentionPlanStore
    entries: dict[str, DefaultRetentionPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultRetentionPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultRetentionPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultRetentionPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultRetentionPlan]:
        return self.inner.list()


def new_cached_default_retention_plan_store(
    inner: MemoryDefaultRetentionPlanStore,
    ttl: int,
    clock: Clock,
) -> DefaultRetentionPlanStore:
    return CachedDefaultRetentionPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultRetentionPlanQuery:
    """Selects default retention plans. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultRetentionPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultRetentionPlan]) -> list[DefaultRetentionPlan]:
        matched: list[DefaultRetentionPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_retention_plans(
    store: DefaultRetentionPlanStore,
    query: DefaultRetentionPlanQuery,
) -> list[DefaultRetentionPlan]:
    return query.apply(store.list())


@dataclass
class DefaultRetentionPlanView:
    """How screens and exports show a default retention plan."""

    code: str
    title: str
    freshness_hours: str
    score: str
    description: str
    reviewer_text: str
    ends_at: str
    discount: str
    active: str
    owner_id: str
    watermark: str
    status_label: str


def to_default_retention_plan_view(item: DefaultRetentionPlan) -> DefaultRetentionPlanView:
    return DefaultRetentionPlanView(
        code=truncate(item.code, 120),
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        score=format(item.score, ".2f"),
        description=item.description,
        reviewer_text=truncate(item.reviewer, 80),
        ends_at=str(item.ends_at),
        discount=format(item.discount, ".2f"),
        active=f"{item.active}",
        owner_id=item.owner_id,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_default_retention_plan_views(items: list[DefaultRetentionPlan]) -> list[DefaultRetentionPlanView]:
    views: list[DefaultRetentionPlanView] = []
    for item in items:
        views.append(to_default_retention_plan_view(item))
    return views


def sum_default_retention_plan_view(view: DefaultRetentionPlanView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_score = float(view.score)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_freshness_hours) + parsed_score + float(parsed_ends_at)


@dataclass
class DefaultRetentionPlanReport:
    """Totals of default retention plans by title."""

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


def build_default_retention_plan_report(
    title: str,
    items: list[DefaultRetentionPlan],
    clock: Clock,
) -> DefaultRetentionPlanReport:
    groups: dict[str, list[DefaultRetentionPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultRetentionPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return DefaultRetentionPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_default_retention_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_retention_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_retention_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def default_retention_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28263.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28263.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_consent_audits_for_plan(items: list[ConsentAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_default_retention_plans_from_audit(items: list[ConsentAudit]) -> list[DefaultRetentionPlan]:
    out: list[DefaultRetentionPlan] = []
    for item in items:
        derived = new_default_retention_plan(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_default_retention_plan(item: DefaultRetentionPlan) -> float:
    return consent_audit_weight(5, True)


def summarize_seasonal_purpose_plans_for_plan(items: list[SeasonalPurposePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_default_retention_plans_from_plan(items: list[SeasonalPurposePlan]) -> list[DefaultRetentionPlan]:
    out: list[DefaultRetentionPlan] = []
    for item in items:
        derived = new_default_retention_plan(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_default_retention_plan(item: DefaultRetentionPlan) -> str:
    return seasonal_purpose_plan_bucket(item.adjusted_volume())
