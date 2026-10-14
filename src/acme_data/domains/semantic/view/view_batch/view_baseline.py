"""View baselines: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.claim.query_plan_claim import QueryPlanClaim
from acme_data.domains.semantic.query_plan.claim.tiered_query_plan_batch import tiered_query_plan_batch_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewBaselineStatus(StrEnum):
    """Where a view baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ViewBaseline:
    """A view baseline. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    name: str
    external_ref: str
    version: int
    created_at: int
    partition: str
    ends_at: int
    sample_rate: float
    revision: int
    status: ViewBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ViewBaselineStatus) -> bool:
        match self.status:
            case ViewBaselineStatus.CREATED:
                match next_:
                    case ViewBaselineStatus.VALIDATED:
                        return True
                return False
            case ViewBaselineStatus.VALIDATED:
                match next_:
                    case ViewBaselineStatus.RETIRED:
                        return True
                return False
            case ViewBaselineStatus.PUBLISHED:
                return next_ == ViewBaselineStatus.RETIRED
        return False

    def move_to(self, next_: ViewBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.revision) + float(self.created_at), 2)

    def copy(self) -> ViewBaseline:
        return ViewBaseline(
            code=self.code,
            title=self.title,
            currency=self.currency,
            name=self.name,
            external_ref=self.external_ref,
            version=self.version,
            created_at=self.created_at,
            partition=self.partition,
            ends_at=self.ends_at,
            sample_rate=self.sample_rate,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_view_baseline(code: str, title: str) -> ViewBaseline:
    """Starts a view baseline in status created."""
    return ViewBaseline(
        code=code,
        title=title,
        currency="",
        name="",
        external_ref="",
        version=0,
        created_at=0,
        partition="",
        ends_at=0,
        sample_rate=0.0,
        revision=0,
        status=ViewBaselineStatus.CREATED,
    )


class ViewBaselineRule(Protocol):
    """A rule a view baseline must pass. Check returns its problems, or none."""

    def check(self, item: ViewBaseline) -> list[str]: ...


@dataclass
class ViewBaselineAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ViewBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class ViewBaselineEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ViewBaseline) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ViewBaselineVersionRangeRule:
    min: int
    max: int

    def check(self, item: ViewBaseline) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewBaselineValidator:
    """Runs every rule of a view baseline."""

    rules: list[ViewBaselineRule]

    def validate(self, item: ViewBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_baseline_validator() -> ViewBaselineValidator:
    return ViewBaselineValidator(
        rules=[ViewBaselineAllowedCodeRule(allowed=["legacy", "pending"]), ViewBaselineEndsAtRangeRule(min=32, max=3600), ViewBaselineVersionRangeRule(min=120, max=1000)],
    )


class ViewBaselineStore(Protocol):
    """Keeps view baselines by code."""

    def find(self, code: str) -> ViewBaseline | None: ...

    def save(self, item: ViewBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewBaseline]: ...


@dataclass
class MemoryViewBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewBaseline]
    order: list[str]

    def find(self, code: str) -> ViewBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewBaseline) -> None:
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

    def list(self) -> list[ViewBaseline]:
        out: list[ViewBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_baseline_store() -> ViewBaselineStore:
    return MemoryViewBaselineStore(items={}, order=[])


@dataclass
class CachedViewBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewBaselineStore
    entries: dict[str, ViewBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewBaseline]:
        return self.inner.list()


def new_cached_view_baseline_store(inner: MemoryViewBaselineStore, ttl: int, clock: Clock) -> ViewBaselineStore:
    return CachedViewBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewBaselineQuery:
    """Selects view baselines. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewBaseline]) -> list[ViewBaseline]:
        matched: list[ViewBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_baselines(store: ViewBaselineStore, query: ViewBaselineQuery) -> list[ViewBaseline]:
    return query.apply(store.list())


class ViewBaselineAdjuster(Protocol):
    """One step of the view baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewBaseline, value: float) -> float: ...


@dataclass
class FlaggedViewBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumViewBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredViewBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ViewBaselineEngine:
    """Runs the view baseline steps in order and keeps a trace of each."""

    steps: list[ViewBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ViewBaseline) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ViewBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_view_baseline_engine(flags: Registry) -> ViewBaselineEngine:
    return ViewBaselineEngine(
        steps=[FlaggedViewBaselineAdjuster(flags=flags, flag="view-baseline-legacy", percent=4.2), MinimumViewBaselineAdjuster(minimum=34.4), TieredViewBaselineAdjuster(bounds=[5477.0, 9786.0], rates=[1.15, 1.1])],
        trace=[],
        floor=3.7,
        ceiling=61075.0,
    )


@dataclass
class ViewBaselineView:
    """How screens and exports show a view baseline."""

    code: str
    title_text: str
    currency: str
    name: str
    external_ref: str
    version_text: str
    created_at: str
    partition: str
    ends_at: str
    sample_rate: str
    revision: str
    status_label: str


def to_view_baseline_view(item: ViewBaseline) -> ViewBaselineView:
    return ViewBaselineView(
        code=item.code,
        title_text=item.title,
        currency=item.currency,
        name=item.name,
        external_ref=item.external_ref,
        version_text=str(item.version),
        created_at=str(item.created_at),
        partition=item.partition,
        ends_at=str(item.ends_at),
        sample_rate=format(item.sample_rate, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_view_baseline_views(items: list[ViewBaseline]) -> list[ViewBaselineView]:
    views: list[ViewBaselineView] = []
    for item in items:
        views.append(to_view_baseline_view(item))
    return views


def sum_view_baseline_view(view: ViewBaselineView) -> float:
    parsed_version = int(view.version_text)
    parsed_created_at = int(view.created_at)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_version) + float(parsed_created_at) + float(parsed_ends_at)


@dataclass
class ViewBaselineReport:
    """Totals of view baselines by title."""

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


def build_view_baseline_report(title: str, items: list[ViewBaseline], clock: Clock) -> ViewBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ViewBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ViewBaselineService:
    """Moves view baselines through their life cycle and keeps a journal of what it did."""

    store: ViewBaselineStore
    validator: ViewBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ViewBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewBaselineStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewBaselineStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view baseline {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_view_baseline_service(store: ViewBaselineStore, clock: Clock, flags: Registry) -> ViewBaselineService:
    return ViewBaselineService(
        store=store,
        validator=default_view_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_view_baseline_engine(flags),
    )


def view_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86825.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86825.0:
            break
        spent += amount
        accepted += 1
    return accepted


def view_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_view_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_query_plan_claims_for_baseline(items: list[QueryPlanClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_view_baselines_from_claim(items: list[QueryPlanClaim]) -> list[ViewBaseline]:
    out: list[ViewBaseline] = []
    for item in items:
        derived = new_view_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_view_baseline(item: ViewBaseline) -> str:
    return tiered_query_plan_batch_bucket(item.effective_exposure())
