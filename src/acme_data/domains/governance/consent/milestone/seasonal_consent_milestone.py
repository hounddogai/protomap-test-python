"""Seasonal consent milestones: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalConsentMilestoneStatus(StrEnum):
    """Where a seasonal consent milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalConsentMilestone:
    """One seasonal consent milestone, with what the planners need to act on it."""

    code: str
    name: str
    budget: float
    expires_at: int
    priority: int
    status: SeasonalConsentMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsentMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsentMilestoneStatus) -> bool:
        match self.status:
            case SeasonalConsentMilestoneStatus.REQUESTED:
                return next_ == SeasonalConsentMilestoneStatus.REVOKED
            case SeasonalConsentMilestoneStatus.GRANTED:
                match next_:
                    case SeasonalConsentMilestoneStatus.EXPIRED:
                        return True
                return False
            case SeasonalConsentMilestoneStatus.REVOKED:
                return next_ == SeasonalConsentMilestoneStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalConsentMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consent milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal consent milestone'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.priority), 2)

    def copy(self) -> SeasonalConsentMilestone:
        return SeasonalConsentMilestone(
            code=self.code,
            name=self.name,
            budget=self.budget,
            expires_at=self.expires_at,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_consent_milestone(code: str, name: str) -> SeasonalConsentMilestone:
    """Starts a seasonal consent milestone in status requested."""
    return SeasonalConsentMilestone(
        code=code,
        name=name,
        budget=0.0,
        expires_at=0,
        priority=0,
        status=SeasonalConsentMilestoneStatus.REQUESTED,
    )


class SeasonalConsentMilestoneRule(Protocol):
    """A rule a seasonal consent milestone must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConsentMilestone) -> list[str]: ...


@dataclass
class SeasonalConsentMilestoneNameLengthRule:
    max_length: int

    def check(self, item: SeasonalConsentMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsentMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalConsentMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsentMilestoneAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalConsentMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class SeasonalConsentMilestoneValidator:
    """Runs every rule of a seasonal consent milestone."""

    rules: list[SeasonalConsentMilestoneRule]

    def validate(self, item: SeasonalConsentMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalConsentMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConsentMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_consent_milestone_validator() -> SeasonalConsentMilestoneValidator:
    return SeasonalConsentMilestoneValidator(
        rules=[SeasonalConsentMilestoneNameLengthRule(max_length=255), SeasonalConsentMilestoneCodeLengthRule(max_length=1000), SeasonalConsentMilestoneAllowedNameRule(allowed=[])],
    )


class SeasonalConsentMilestoneStore(Protocol):
    """Keeps seasonal consent milestones by code."""

    def find(self, code: str) -> SeasonalConsentMilestone | None: ...

    def save(self, item: SeasonalConsentMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConsentMilestone]: ...


@dataclass
class MemorySeasonalConsentMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConsentMilestone]
    order: list[str]

    def find(self, code: str) -> SeasonalConsentMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConsentMilestone) -> None:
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

    def list(self) -> list[SeasonalConsentMilestone]:
        out: list[SeasonalConsentMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_consent_milestone_store() -> SeasonalConsentMilestoneStore:
    return MemorySeasonalConsentMilestoneStore(items={}, order=[])


@dataclass
class CachedSeasonalConsentMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConsentMilestoneStore
    entries: dict[str, SeasonalConsentMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConsentMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConsentMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConsentMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConsentMilestone]:
        return self.inner.list()


def new_cached_seasonal_consent_milestone_store(
    inner: MemorySeasonalConsentMilestoneStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConsentMilestoneStore:
    return CachedSeasonalConsentMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConsentMilestoneQuery:
    """Selects seasonal consent milestones. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConsentMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConsentMilestone]) -> list[SeasonalConsentMilestone]:
        matched: list[SeasonalConsentMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_consent_milestones(
    store: SeasonalConsentMilestoneStore,
    query: SeasonalConsentMilestoneQuery,
) -> list[SeasonalConsentMilestone]:
    return query.apply(store.list())


class SeasonalConsentMilestoneFactor(Protocol):
    """One step of the seasonal consent milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConsentMilestone, value: float) -> float: ...


@dataclass
class PercentSeasonalConsentMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalConsentMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSeasonalConsentMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalConsentMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalConsentMilestoneBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: SeasonalConsentMilestone, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class SeasonalConsentMilestoneEngine:
    """Runs the seasonal consent milestone steps in order and keeps a trace of each."""

    steps: list[SeasonalConsentMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalConsentMilestone) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalConsentMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_consent_milestone_engine(flags: Registry) -> SeasonalConsentMilestoneEngine:
    return SeasonalConsentMilestoneEngine(
        steps=[PercentSeasonalConsentMilestoneAdjuster(percent=-14.5), FlaggedSeasonalConsentMilestoneAdjuster(flags=flags, flag="seasonal-consent-milestone-weighted", percent=-6.9), SeasonalConsentMilestoneBudgetOffsetAdjuster(weight=0.17)],
        trace=[],
        floor=2.5,
        ceiling=18280.2,
    )


@dataclass
class SeasonalConsentMilestoneView:
    """How screens and exports show a seasonal consent milestone."""

    code_text: str
    name: str
    budget_text: str
    expires_at_text: str
    priority_text: str
    status_label: str


def to_seasonal_consent_milestone_view(item: SeasonalConsentMilestone) -> SeasonalConsentMilestoneView:
    return SeasonalConsentMilestoneView(
        code_text=item.code,
        name=item.name,
        budget_text=format(item.budget, ".2f"),
        expires_at_text=str(item.expires_at),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_consent_milestone_views(
    items: list[SeasonalConsentMilestone],
) -> list[SeasonalConsentMilestoneView]:
    views: list[SeasonalConsentMilestoneView] = []
    for item in items:
        views.append(to_seasonal_consent_milestone_view(item))
    return views


def sum_seasonal_consent_milestone_view(view: SeasonalConsentMilestoneView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_expires_at = int(view.expires_at_text)
    parsed_priority = int(view.priority_text)
    return parsed_budget + float(parsed_expires_at) + float(parsed_priority)


@dataclass
class SeasonalConsentMilestoneReport:
    """Totals of seasonal consent milestones by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_seasonal_consent_milestone_report(
    title: str,
    items: list[SeasonalConsentMilestone],
    clock: Clock,
) -> SeasonalConsentMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalConsentMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_consent_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def seasonal_consent_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_seasonal_consent_milestone(score: float) -> str:
    """Names the band a seasonal consent milestone score falls in."""
    if score < 45.0:
        return "elevated"
    if score < 58.9:
        return "medium"
    return "minimal"
