"""Tag policy budgets: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.template.lenient_glossary_term_draft import (
    normalize_lenient_glossary_term_draft_code,
)
from acme_data.domains.catalogops.glossary_term.template.weighted_glossary_term_bundle import (
    WeightedGlossaryTermBundle,
)
from acme_data.domains.catalogops.tag_policy.policy_mapping.fallback_tag_policy_mapping import (
    FallbackTagPolicyMapping,
)
from acme_data.domains.catalogops.tag_policy.policy_mapping.tag_policy_allocation import (
    tag_policy_allocation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TagPolicyBudgetStatus(StrEnum):
    """Where a tag policy budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TagPolicyBudget:
    """One tag policy budget, with what the planners need to act on it."""

    code: str
    name: str
    notes: str
    grace_days: int
    threshold: float
    ratio: float
    window_days: int
    status: TagPolicyBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyBudgetStatus) -> bool:
        match self.status:
            case TagPolicyBudgetStatus.DRAFT:
                match next_:
                    case TagPolicyBudgetStatus.PENDING:
                        return True
                return False
            case TagPolicyBudgetStatus.PENDING:
                return next_ == TagPolicyBudgetStatus.ACTIVE
            case TagPolicyBudgetStatus.ACTIVE:
                match next_:
                    case TagPolicyBudgetStatus.SUSPENDED | TagPolicyBudgetStatus.CLOSED:
                        return True
                return False
            case TagPolicyBudgetStatus.SUSPENDED:
                match next_:
                    case TagPolicyBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.grace_days) + float(self.window_days), 2)

    def copy(self) -> TagPolicyBudget:
        return TagPolicyBudget(
            code=self.code,
            name=self.name,
            notes=self.notes,
            grace_days=self.grace_days,
            threshold=self.threshold,
            ratio=self.ratio,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tag_policy_budget(code: str, name: str) -> TagPolicyBudget:
    """Starts a tag policy budget in status draft."""
    return TagPolicyBudget(
        code=code,
        name=name,
        notes="",
        grace_days=0,
        threshold=0.0,
        ratio=0.0,
        window_days=0,
        status=TagPolicyBudgetStatus.DRAFT,
    )


class TagPolicyBudgetStore(Protocol):
    """Keeps tag policy budgets by code."""

    def find(self, code: str) -> TagPolicyBudget | None: ...

    def save(self, item: TagPolicyBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyBudget]: ...


@dataclass
class MemoryTagPolicyBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyBudget]
    order: list[str]

    def find(self, code: str) -> TagPolicyBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyBudget) -> None:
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

    def list(self) -> list[TagPolicyBudget]:
        out: list[TagPolicyBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_budget_store() -> TagPolicyBudgetStore:
    return MemoryTagPolicyBudgetStore(items={}, order=[])


@dataclass
class CachedTagPolicyBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyBudgetStore
    entries: dict[str, TagPolicyBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyBudget]:
        return self.inner.list()


def new_cached_tag_policy_budget_store(
    inner: MemoryTagPolicyBudgetStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyBudgetStore:
    return CachedTagPolicyBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyBudgetQuery:
    """Selects tag policy budgets. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyBudget]) -> list[TagPolicyBudget]:
        matched: list[TagPolicyBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_budgets(store: TagPolicyBudgetStore, query: TagPolicyBudgetQuery) -> list[TagPolicyBudget]:
    return query.apply(store.list())


class TagPolicyBudgetFactor(Protocol):
    """One step of the tag policy budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyBudget, value: float) -> float: ...


@dataclass
class PercentTagPolicyBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameTagPolicyBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TagPolicyBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedTagPolicyBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyBudgetWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: TagPolicyBudget, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class CapTagPolicyBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TagPolicyBudgetEngine:
    """Runs the tag policy budget steps in order and keeps a trace of each."""

    steps: list[TagPolicyBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TagPolicyBudget) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[TagPolicyBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tag_policy_budget_engine(flags: Registry) -> TagPolicyBudgetEngine:
    return TagPolicyBudgetEngine(
        steps=[PercentTagPolicyBudgetAdjuster(percent=16.2), NameTagPolicyBudgetAdjuster(factors={"north": 1.04, "central": 1.15, "west": 1.03}), FlaggedTagPolicyBudgetAdjuster(flags=flags, flag="tag-policy-budget-rolling", percent=-6.8), TagPolicyBudgetWindowDaysOffsetAdjuster(weight=0.81), CapTagPolicyBudgetAdjuster(cap=28092.0)],
        trace=[],
        floor=2.2,
        ceiling=46758.8,
    )


@dataclass
class TagPolicyBudgetReport:
    """Totals of tag policy budgets by name."""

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


def build_tag_policy_budget_report(title: str, items: list[TagPolicyBudget], clock: Clock) -> TagPolicyBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return TagPolicyBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tag_policy_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tag_policy_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def tag_policy_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83947.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83947.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_glossary_term_bundles_for_budget(
    items: list[WeightedGlossaryTermBundle],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_tag_policy_budgets_from_bundle(items: list[WeightedGlossaryTermBundle]) -> list[TagPolicyBudget]:
    out: list[TagPolicyBudget] = []
    for item in items:
        derived = new_tag_policy_budget(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_tag_policy_budget(item: TagPolicyBudget) -> str:
    return normalize_lenient_glossary_term_draft_code(item.code)


def summarize_fallback_tag_policy_mappings_for_budget(items: list[FallbackTagPolicyMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_tag_policy_budgets_from_mapping(items: list[FallbackTagPolicyMapping]) -> list[TagPolicyBudget]:
    out: list[TagPolicyBudget] = []
    for item in items:
        derived = new_tag_policy_budget(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_tag_policy_budget(item: TagPolicyBudget) -> float:
    return tag_policy_allocation_weight(3, True)
