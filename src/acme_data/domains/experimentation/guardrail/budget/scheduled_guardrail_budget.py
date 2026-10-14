"""Scheduled guardrail budgets: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledGuardrailBudgetStatus(StrEnum):
    """Where a scheduled guardrail budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledGuardrailBudget:
    """One scheduled guardrail budget, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    threshold: float
    revision: int
    checksum: str
    status: ScheduledGuardrailBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledGuardrailBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledGuardrailBudgetStatus) -> bool:
        match self.status:
            case ScheduledGuardrailBudgetStatus.REQUESTED:
                match next_:
                    case ScheduledGuardrailBudgetStatus.REVOKED:
                        return True
                return False
            case ScheduledGuardrailBudgetStatus.GRANTED:
                return next_ == ScheduledGuardrailBudgetStatus.REVOKED or next_ == ScheduledGuardrailBudgetStatus.EXPIRED
            case ScheduledGuardrailBudgetStatus.REVOKED:
                match next_:
                    case ScheduledGuardrailBudgetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledGuardrailBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled guardrail budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(float(self.revision) + self.threshold, 2)

    def copy(self) -> ScheduledGuardrailBudget:
        return ScheduledGuardrailBudget(
            code=self.code,
            label=self.label,
            region=self.region,
            threshold=self.threshold,
            revision=self.revision,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_guardrail_budget(code: str, label: str) -> ScheduledGuardrailBudget:
    """Starts a scheduled guardrail budget in status requested."""
    return ScheduledGuardrailBudget(
        code=code,
        label=label,
        region="",
        threshold=0.0,
        revision=0,
        checksum="",
        status=ScheduledGuardrailBudgetStatus.REQUESTED,
    )


class ScheduledGuardrailBudgetStore(Protocol):
    """Keeps scheduled guardrail budgets by code."""

    def find(self, code: str) -> ScheduledGuardrailBudget | None: ...

    def save(self, item: ScheduledGuardrailBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledGuardrailBudget]: ...


@dataclass
class MemoryScheduledGuardrailBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledGuardrailBudget]
    order: list[str]

    def find(self, code: str) -> ScheduledGuardrailBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledGuardrailBudget) -> None:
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

    def list(self) -> list[ScheduledGuardrailBudget]:
        out: list[ScheduledGuardrailBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_guardrail_budget_store() -> ScheduledGuardrailBudgetStore:
    return MemoryScheduledGuardrailBudgetStore(items={}, order=[])


@dataclass
class CachedScheduledGuardrailBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledGuardrailBudgetStore
    entries: dict[str, ScheduledGuardrailBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledGuardrailBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledGuardrailBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledGuardrailBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledGuardrailBudget]:
        return self.inner.list()


def new_cached_scheduled_guardrail_budget_store(
    inner: MemoryScheduledGuardrailBudgetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledGuardrailBudgetStore:
    return CachedScheduledGuardrailBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledGuardrailBudgetQuery:
    """Selects scheduled guardrail budgets. Empty fields match all."""

    region: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledGuardrailBudget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledGuardrailBudget]) -> list[ScheduledGuardrailBudget]:
        matched: list[ScheduledGuardrailBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_guardrail_budgets(
    store: ScheduledGuardrailBudgetStore,
    query: ScheduledGuardrailBudgetQuery,
) -> list[ScheduledGuardrailBudget]:
    return query.apply(store.list())


class ScheduledGuardrailBudgetAdjuster(Protocol):
    """One step of the scheduled guardrail budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledGuardrailBudget, value: float) -> float: ...


@dataclass
class TieredScheduledGuardrailBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledGuardrailBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledGuardrailBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledGuardrailBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingScheduledGuardrailBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledGuardrailBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledGuardrailBudgetEngine:
    """Runs the scheduled guardrail budget steps in order and keeps a trace of each."""

    steps: list[ScheduledGuardrailBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledGuardrailBudget) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ScheduledGuardrailBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_guardrail_budget_engine() -> ScheduledGuardrailBudgetEngine:
    return ScheduledGuardrailBudgetEngine(
        steps=[TieredScheduledGuardrailBudgetAdjuster(bounds=[4716.0, 6628.0], rates=[1.12, 0.8]), MinimumScheduledGuardrailBudgetAdjuster(minimum=9.6), RoundingScheduledGuardrailBudgetAdjuster(step=5.0)],
        trace=[],
        floor=5.0,
        ceiling=51906.3,
    )


@dataclass
class ScheduledGuardrailBudgetView:
    """How screens and exports show a scheduled guardrail budget."""

    code_text: str
    label: str
    region: str
    threshold: str
    revision: str
    checksum: str
    status_label: str


def to_scheduled_guardrail_budget_view(item: ScheduledGuardrailBudget) -> ScheduledGuardrailBudgetView:
    return ScheduledGuardrailBudgetView(
        code_text=item.code,
        label=truncate(item.label, 120),
        region=truncate(item.region, 40),
        threshold=format(item.threshold, ".2f"),
        revision=str(item.revision),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_guardrail_budget_views(
    items: list[ScheduledGuardrailBudget],
) -> list[ScheduledGuardrailBudgetView]:
    views: list[ScheduledGuardrailBudgetView] = []
    for item in items:
        views.append(to_scheduled_guardrail_budget_view(item))
    return views


def sum_scheduled_guardrail_budget_view(view: ScheduledGuardrailBudgetView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_revision = int(view.revision)
    return parsed_threshold + float(parsed_revision)


@dataclass
class ScheduledGuardrailBudgetReport:
    """Totals of scheduled guardrail budgets by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_scheduled_guardrail_budget_report(
    title: str,
    items: list[ScheduledGuardrailBudget],
    clock: Clock,
) -> ScheduledGuardrailBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledGuardrailBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_guardrail_budget(score: float) -> str:
    """Names the band a scheduled guardrail budget score falls in."""
    if score < 21.0:
        return "ok"
    if score < 24.8:
        return "medium"
    if score < 27.4:
        return "high"
    if score < 44.2:
        return "watch"
    return "low"


def scheduled_guardrail_budget_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_scheduled_guardrail_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_scheduled_guardrail_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-guardrail-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
