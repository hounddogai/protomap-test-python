"""Weighted view plans: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedViewPlanStatus(StrEnum):
    """Where a weighted view plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedViewPlan:
    """The record of a weighted view plan and its current status."""

    code: str
    title: str
    amount: float
    drift: float
    attempts: int
    channel: str
    ends_at: int
    status: WeightedViewPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedViewPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedViewPlanStatus) -> bool:
        match self.status:
            case WeightedViewPlanStatus.DRAFT:
                return next_ == WeightedViewPlanStatus.SUSPENDED
            case WeightedViewPlanStatus.PENDING:
                match next_:
                    case WeightedViewPlanStatus.ACTIVE:
                        return True
                return False
            case WeightedViewPlanStatus.ACTIVE:
                return next_ == WeightedViewPlanStatus.CLOSED
            case WeightedViewPlanStatus.SUSPENDED:
                return next_ == WeightedViewPlanStatus.CLOSED
        return False

    def move_to(self, next_: WeightedViewPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted view plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted view plan'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.ends_at) - self.drift, 2)

    def copy(self) -> WeightedViewPlan:
        return WeightedViewPlan(
            code=self.code,
            title=self.title,
            amount=self.amount,
            drift=self.drift,
            attempts=self.attempts,
            channel=self.channel,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_view_plan(code: str, title: str) -> WeightedViewPlan:
    """Starts a weighted view plan in status draft."""
    return WeightedViewPlan(
        code=code,
        title=title,
        amount=0.0,
        drift=0.0,
        attempts=0,
        channel="",
        ends_at=0,
        status=WeightedViewPlanStatus.DRAFT,
    )


class WeightedViewPlanRule(Protocol):
    """A rule a weighted view plan must pass. Check returns its problems, or none."""

    def check(self, item: WeightedViewPlan) -> list[str]: ...


@dataclass
class WeightedViewPlanAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedViewPlan) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedViewPlanCodePrefixRule:
    prefix: str

    def check(self, item: WeightedViewPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedViewPlanTitleLengthRule:
    max_length: int

    def check(self, item: WeightedViewPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewPlanCodeLengthRule:
    max_length: int

    def check(self, item: WeightedViewPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewPlanEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedViewPlan) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class WeightedViewPlanValidator:
    """Runs every rule of a weighted view plan."""

    rules: list[WeightedViewPlanRule]

    def validate(self, item: WeightedViewPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedViewPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedViewPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_view_plan_validator() -> WeightedViewPlanValidator:
    return WeightedViewPlanValidator(
        rules=[WeightedViewPlanAmountRangeRule(min=6.0, max=741.8), WeightedViewPlanCodePrefixRule(prefix="X"), WeightedViewPlanTitleLengthRule(max_length=3600), WeightedViewPlanCodeLengthRule(max_length=120), WeightedViewPlanEndsAtRangeRule(min=64, max=86400)],
    )


class WeightedViewPlanStore(Protocol):
    """Keeps weighted view plans by code."""

    def find(self, code: str) -> WeightedViewPlan | None: ...

    def save(self, item: WeightedViewPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedViewPlan]: ...


@dataclass
class MemoryWeightedViewPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedViewPlan]
    order: list[str]

    def find(self, code: str) -> WeightedViewPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedViewPlan) -> None:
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

    def list(self) -> list[WeightedViewPlan]:
        out: list[WeightedViewPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_view_plan_store() -> WeightedViewPlanStore:
    return MemoryWeightedViewPlanStore(items={}, order=[])


@dataclass
class CachedWeightedViewPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedViewPlanStore
    entries: dict[str, WeightedViewPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedViewPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedViewPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedViewPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedViewPlan]:
        return self.inner.list()


def new_cached_weighted_view_plan_store(
    inner: MemoryWeightedViewPlanStore,
    ttl: int,
    clock: Clock,
) -> WeightedViewPlanStore:
    return CachedWeightedViewPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class WeightedViewPlanQuery:
    """Selects weighted view plans. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedViewPlan) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedViewPlan]) -> list[WeightedViewPlan]:
        matched: list[WeightedViewPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_view_plans(store: WeightedViewPlanStore, query: WeightedViewPlanQuery) -> list[WeightedViewPlan]:
    return query.apply(store.list())


class WeightedViewPlanAdjuster(Protocol):
    """One step of the weighted view plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedViewPlan, value: float) -> float: ...


@dataclass
class CapWeightedViewPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedViewPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWeightedViewPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedViewPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedViewPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedViewPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedViewPlanEngine:
    """Runs the weighted view plan steps in order and keeps a trace of each."""

    steps: list[WeightedViewPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedViewPlan) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[WeightedViewPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_view_plan_engine(flags: Registry) -> WeightedViewPlanEngine:
    return WeightedViewPlanEngine(
        steps=[CapWeightedViewPlanAdjuster(cap=18485.0), FlaggedWeightedViewPlanAdjuster(flags=flags, flag="weighted-view-plan-batched", percent=-3.2), TieredWeightedViewPlanAdjuster(bounds=[1343.0, 9559.0], rates=[0.99, 0.86])],
        trace=[],
        floor=0.2,
        ceiling=57199.4,
    )


@dataclass
class WeightedViewPlanView:
    """How screens and exports show a weighted view plan."""

    code: str
    title: str
    amount_text: str
    drift_text: str
    attempts: str
    channel_text: str
    ends_at_text: str
    status_label: str


def to_weighted_view_plan_view(item: WeightedViewPlan) -> WeightedViewPlanView:
    return WeightedViewPlanView(
        code=truncate(item.code, 64),
        title=item.title,
        amount_text=format(item.amount, ".2f"),
        drift_text=format(item.drift, ".2f"),
        attempts=str(item.attempts),
        channel_text=truncate(item.channel, 120),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_view_plan_views(items: list[WeightedViewPlan]) -> list[WeightedViewPlanView]:
    views: list[WeightedViewPlanView] = []
    for item in items:
        views.append(to_weighted_view_plan_view(item))
    return views


def sum_weighted_view_plan_view(view: WeightedViewPlanView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_drift = float(view.drift_text)
    parsed_attempts = int(view.attempts)
    return parsed_amount + parsed_drift + float(parsed_attempts)


@dataclass
class WeightedViewPlanReport:
    """Totals of weighted view plans by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_weighted_view_plan_report(
    title: str,
    items: list[WeightedViewPlan],
    clock: Clock,
) -> WeightedViewPlanReport:
    groups: dict[str, list[WeightedViewPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedViewPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return WeightedViewPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_view_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45637.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45637.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_view_plan(score: float) -> str:
    """Names the band a weighted view plan score falls in."""
    if score < 26.3:
        return "minimal"
    if score < 40.9:
        return "high"
    if score < 93.0:
        return "elevated"
    return "critical"


def weighted_view_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_view_plan_code(code: str) -> str:
    """Puts a weighted view plan code in its canonical WVP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WVP-"):
        return clean
    return f"WVP-{clean.replace(' ', '-')}"
