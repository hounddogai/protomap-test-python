"""Adaptive chargeback baselines: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.quota.strict_warehouse_credit_review import (
    StrictWarehouseCreditReview,
    strict_warehouse_credit_review_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveChargebackBaselineStatus(StrEnum):
    """Where a adaptive chargeback baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveChargebackBaseline:
    """A adaptive chargeback baseline. Its code is unique within a tenant."""

    code: str
    label: str
    cost: float
    description: str
    category: str
    pinned: bool
    status: AdaptiveChargebackBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveChargebackBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveChargebackBaselineStatus) -> bool:
        match self.status:
            case AdaptiveChargebackBaselineStatus.IDLE:
                return next_ == AdaptiveChargebackBaselineStatus.DRAINING or next_ == AdaptiveChargebackBaselineStatus.STOPPED
            case AdaptiveChargebackBaselineStatus.WARMING:
                return next_ == AdaptiveChargebackBaselineStatus.READY
            case AdaptiveChargebackBaselineStatus.READY:
                match next_:
                    case AdaptiveChargebackBaselineStatus.DRAINING:
                        return True
                return False
            case AdaptiveChargebackBaselineStatus.DRAINING:
                return next_ == AdaptiveChargebackBaselineStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveChargebackBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive chargeback baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive chargeback baseline'} {self.code}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> AdaptiveChargebackBaseline:
        return AdaptiveChargebackBaseline(
            code=self.code,
            label=self.label,
            cost=self.cost,
            description=self.description,
            category=self.category,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_chargeback_baseline(code: str, label: str) -> AdaptiveChargebackBaseline:
    """Starts a adaptive chargeback baseline in status idle."""
    return AdaptiveChargebackBaseline(
        code=code,
        label=label,
        cost=0.0,
        description="",
        category="",
        pinned=False,
        status=AdaptiveChargebackBaselineStatus.IDLE,
    )


class AdaptiveChargebackBaselineRule(Protocol):
    """A rule a adaptive chargeback baseline must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveChargebackBaseline) -> list[str]: ...


@dataclass
class AdaptiveChargebackBaselineCategoryLengthRule:
    max_length: int

    def check(self, item: AdaptiveChargebackBaseline) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveChargebackBaselineRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveChargebackBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveChargebackBaselineAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: AdaptiveChargebackBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is expired"]
        return []


@dataclass
class AdaptiveChargebackBaselineValidator:
    """Runs every rule of a adaptive chargeback baseline."""

    rules: list[AdaptiveChargebackBaselineRule]

    def validate(self, item: AdaptiveChargebackBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveChargebackBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveChargebackBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_chargeback_baseline_validator() -> AdaptiveChargebackBaselineValidator:
    return AdaptiveChargebackBaselineValidator(
        rules=[AdaptiveChargebackBaselineCategoryLengthRule(max_length=120), AdaptiveChargebackBaselineRequiredLabelRule(message="adaptive chargeback baseline needs a value"), AdaptiveChargebackBaselineAllowedDescriptionRule(allowed=["lenient", "strict", "batched"])],
    )


class AdaptiveChargebackBaselineStore(Protocol):
    """Keeps adaptive chargeback baselines by code."""

    def find(self, code: str) -> AdaptiveChargebackBaseline | None: ...

    def save(self, item: AdaptiveChargebackBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveChargebackBaseline]: ...


@dataclass
class MemoryAdaptiveChargebackBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveChargebackBaseline]
    order: list[str]

    def find(self, code: str) -> AdaptiveChargebackBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveChargebackBaseline) -> None:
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

    def list(self) -> list[AdaptiveChargebackBaseline]:
        out: list[AdaptiveChargebackBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_chargeback_baseline_store() -> AdaptiveChargebackBaselineStore:
    return MemoryAdaptiveChargebackBaselineStore(items={}, order=[])


@dataclass
class CachedAdaptiveChargebackBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveChargebackBaselineStore
    entries: dict[str, AdaptiveChargebackBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveChargebackBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveChargebackBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveChargebackBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveChargebackBaseline]:
        return self.inner.list()


def new_cached_adaptive_chargeback_baseline_store(
    inner: MemoryAdaptiveChargebackBaselineStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveChargebackBaselineStore:
    return CachedAdaptiveChargebackBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveChargebackBaselineQuery:
    """Selects adaptive chargeback baselines. Empty fields match all."""

    category: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveChargebackBaseline) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveChargebackBaseline]) -> list[AdaptiveChargebackBaseline]:
        matched: list[AdaptiveChargebackBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_chargeback_baselines(
    store: AdaptiveChargebackBaselineStore,
    query: AdaptiveChargebackBaselineQuery,
) -> list[AdaptiveChargebackBaseline]:
    return query.apply(store.list())


class AdaptiveChargebackBaselineFactor(Protocol):
    """One step of the adaptive chargeback baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveChargebackBaseline, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveChargebackBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveChargebackBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveChargebackBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveChargebackBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptiveChargebackBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveChargebackBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveChargebackBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveChargebackBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveChargebackBaselineEngine:
    """Runs the adaptive chargeback baseline steps in order and keeps a trace of each."""

    steps: list[AdaptiveChargebackBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveChargebackBaseline) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[AdaptiveChargebackBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_chargeback_baseline_engine(flags: Registry) -> AdaptiveChargebackBaselineEngine:
    return AdaptiveChargebackBaselineEngine(
        steps=[FlaggedAdaptiveChargebackBaselineAdjuster(flags=flags, flag="adaptive-chargeback-baseline-strict", percent=3.1), TieredAdaptiveChargebackBaselineAdjuster(bounds=[1949.0, 6516.0, 6716.0, 9690.0], rates=[1.18, 1.05, 0.91, 0.97]), CapAdaptiveChargebackBaselineAdjuster(cap=29266.0), MinimumAdaptiveChargebackBaselineAdjuster(minimum=9.5)],
        trace=[],
        floor=5.0,
        ceiling=98599.9,
    )


@dataclass
class AdaptiveChargebackBaselineView:
    """How screens and exports show a adaptive chargeback baseline."""

    code: str
    label: str
    cost: str
    description: str
    category_text: str
    pinned: str
    status_label: str


def to_adaptive_chargeback_baseline_view(item: AdaptiveChargebackBaseline) -> AdaptiveChargebackBaselineView:
    return AdaptiveChargebackBaselineView(
        code=item.code,
        label=item.label,
        cost=format(item.cost, ".2f"),
        description=item.description,
        category_text=item.category,
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_chargeback_baseline_views(
    items: list[AdaptiveChargebackBaseline],
) -> list[AdaptiveChargebackBaselineView]:
    views: list[AdaptiveChargebackBaselineView] = []
    for item in items:
        views.append(to_adaptive_chargeback_baseline_view(item))
    return views


def sum_adaptive_chargeback_baseline_view(view: AdaptiveChargebackBaselineView) -> float:
    parsed_cost = float(view.cost)
    return parsed_cost


@dataclass
class AdaptiveChargebackBaselineReport:
    """Totals of adaptive chargeback baselines by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_adaptive_chargeback_baseline_report(
    title: str,
    items: list[AdaptiveChargebackBaseline],
    clock: Clock,
) -> AdaptiveChargebackBaselineReport:
    groups: dict[str, list[AdaptiveChargebackBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveChargebackBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveChargebackBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveChargebackBaselineService:
    """Moves adaptive chargeback baselines through their life cycle and keeps a journal of what it did."""

    store: AdaptiveChargebackBaselineStore
    validator: AdaptiveChargebackBaselineValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveChargebackBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive chargeback baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveChargebackBaselineStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive chargeback baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveChargebackBaselineStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive chargeback baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_chargeback_baseline_service(
    store: AdaptiveChargebackBaselineStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveChargebackBaselineService:
    return AdaptiveChargebackBaselineService(
        store=store,
        validator=default_adaptive_chargeback_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_chargeback_baseline_engine(flags),
    )


def adaptive_chargeback_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_adaptive_chargeback_baseline(score: float) -> str:
    """Names the band a adaptive chargeback baseline score falls in."""
    if score < 19.4:
        return "elevated"
    if score < 33.0:
        return "watch"
    if score < 73.8:
        return "ok"
    if score < 91.2:
        return "medium"
    return "minimal"


def summarize_strict_warehouse_credit_reviews_for_baseline(
    items: list[StrictWarehouseCreditReview],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_adaptive_chargeback_baselines_from_review(
    items: list[StrictWarehouseCreditReview],
) -> list[AdaptiveChargebackBaseline]:
    out: list[AdaptiveChargebackBaseline] = []
    for item in items:
        derived = new_adaptive_chargeback_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_adaptive_chargeback_baseline(item: AdaptiveChargebackBaseline) -> str:
    return strict_warehouse_credit_review_bucket(item.measured_value())
