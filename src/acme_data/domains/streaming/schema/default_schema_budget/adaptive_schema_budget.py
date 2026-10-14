"""Adaptive schema budgets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveSchemaBudgetStatus(StrEnum):
    """Where a adaptive schema budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveSchemaBudget:
    """The record of a adaptive schema budget and its current status."""

    code: str
    title: str
    partition: str
    source: str
    country: str
    ratio: float
    timezone: str
    phone: str
    cost: float
    row_count: int
    status: AdaptiveSchemaBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSchemaBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSchemaBudgetStatus) -> bool:
        match self.status:
            case AdaptiveSchemaBudgetStatus.PROPOSED:
                return next_ == AdaptiveSchemaBudgetStatus.APPROVED or next_ == AdaptiveSchemaBudgetStatus.REJECTED
            case AdaptiveSchemaBudgetStatus.APPROVED:
                return next_ == AdaptiveSchemaBudgetStatus.REJECTED or next_ == AdaptiveSchemaBudgetStatus.WITHDRAWN
            case AdaptiveSchemaBudgetStatus.REJECTED:
                match next_:
                    case AdaptiveSchemaBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveSchemaBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive schema budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive schema budget'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.cost * self.ratio, 2)

    def copy(self) -> AdaptiveSchemaBudget:
        return AdaptiveSchemaBudget(
            code=self.code,
            title=self.title,
            partition=self.partition,
            source=self.source,
            country=self.country,
            ratio=self.ratio,
            timezone=self.timezone,
            phone=self.phone,
            cost=self.cost,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_schema_budget(code: str, title: str) -> AdaptiveSchemaBudget:
    """Starts a adaptive schema budget in status proposed."""
    return AdaptiveSchemaBudget(
        code=code,
        title=title,
        partition="",
        source="",
        country="",
        ratio=0.0,
        timezone="",
        phone="",
        cost=0.0,
        row_count=0,
        status=AdaptiveSchemaBudgetStatus.PROPOSED,
    )


class AdaptiveSchemaBudgetRule(Protocol):
    """A rule a adaptive schema budget must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSchemaBudget) -> list[str]: ...


@dataclass
class AdaptiveSchemaBudgetRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveSchemaBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSchemaBudgetRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveSchemaBudget) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveSchemaBudgetCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveSchemaBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveSchemaBudgetValidator:
    """Runs every rule of a adaptive schema budget."""

    rules: list[AdaptiveSchemaBudgetRule]

    def validate(self, item: AdaptiveSchemaBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveSchemaBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSchemaBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_schema_budget_validator() -> AdaptiveSchemaBudgetValidator:
    return AdaptiveSchemaBudgetValidator(
        rules=[AdaptiveSchemaBudgetRequiredCodeRule(message="adaptive schema budget needs this field"), AdaptiveSchemaBudgetRowCountRangeRule(min=32, max=3600), AdaptiveSchemaBudgetCodePrefixRule(prefix="X")],
    )


class AdaptiveSchemaBudgetStore(Protocol):
    """Keeps adaptive schema budgets by code."""

    def find(self, code: str) -> AdaptiveSchemaBudget | None: ...

    def save(self, item: AdaptiveSchemaBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSchemaBudget]: ...


@dataclass
class MemoryAdaptiveSchemaBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSchemaBudget]
    order: list[str]

    def find(self, code: str) -> AdaptiveSchemaBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSchemaBudget) -> None:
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

    def list(self) -> list[AdaptiveSchemaBudget]:
        out: list[AdaptiveSchemaBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_schema_budget_store() -> AdaptiveSchemaBudgetStore:
    return MemoryAdaptiveSchemaBudgetStore(items={}, order=[])


@dataclass
class CachedAdaptiveSchemaBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSchemaBudgetStore
    entries: dict[str, AdaptiveSchemaBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSchemaBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSchemaBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSchemaBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSchemaBudget]:
        return self.inner.list()


def new_cached_adaptive_schema_budget_store(
    inner: MemoryAdaptiveSchemaBudgetStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSchemaBudgetStore:
    return CachedAdaptiveSchemaBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSchemaBudgetQuery:
    """Selects adaptive schema budgets. Empty fields match all."""

    source: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSchemaBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSchemaBudget]) -> list[AdaptiveSchemaBudget]:
        matched: list[AdaptiveSchemaBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_schema_budgets(
    store: AdaptiveSchemaBudgetStore,
    query: AdaptiveSchemaBudgetQuery,
) -> list[AdaptiveSchemaBudget]:
    return query.apply(store.list())


@dataclass
class AdaptiveSchemaBudgetView:
    """How screens and exports show a adaptive schema budget."""

    code: str
    title_text: str
    partition: str
    source_text: str
    country_text: str
    ratio: str
    timezone: str
    phone: str
    cost: str
    row_count_text: str
    status_label: str


def to_adaptive_schema_budget_view(item: AdaptiveSchemaBudget) -> AdaptiveSchemaBudgetView:
    return AdaptiveSchemaBudgetView(
        code=item.code,
        title_text=truncate(item.title, 120),
        partition=truncate(item.partition, 80),
        source_text=truncate(item.source, 40),
        country_text=truncate(item.country, 120),
        ratio=format(item.ratio, ".2f"),
        timezone=truncate(item.timezone, 64),
        phone=truncate(item.phone, 120),
        cost=format(item.cost, ".2f"),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_schema_budget_views(items: list[AdaptiveSchemaBudget]) -> list[AdaptiveSchemaBudgetView]:
    views: list[AdaptiveSchemaBudgetView] = []
    for item in items:
        views.append(to_adaptive_schema_budget_view(item))
    return views


def sum_adaptive_schema_budget_view(view: AdaptiveSchemaBudgetView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_cost = float(view.cost)
    parsed_row_count = int(view.row_count_text)
    return parsed_ratio + parsed_cost + float(parsed_row_count)


@dataclass
class AdaptiveSchemaBudgetReport:
    """Totals of adaptive schema budgets by source."""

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


def build_adaptive_schema_budget_report(
    title: str,
    items: list[AdaptiveSchemaBudget],
    clock: Clock,
) -> AdaptiveSchemaBudgetReport:
    groups: dict[str, list[AdaptiveSchemaBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveSchemaBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return AdaptiveSchemaBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveSchemaBudgetManager:
    """Moves adaptive schema budgets through their life cycle and keeps a journal of what it did."""

    store: AdaptiveSchemaBudgetStore
    validator: AdaptiveSchemaBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schema budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveSchemaBudgetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schema budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveSchemaBudgetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_adaptive_schema_budget_manager(
    store: AdaptiveSchemaBudgetStore,
    clock: Clock,
) -> AdaptiveSchemaBudgetManager:
    return AdaptiveSchemaBudgetManager(
        store=store,
        validator=default_adaptive_schema_budget_validator(),
        clock=clock,
        journal=[],
    )


def adaptive_schema_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90882.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90882.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_adaptive_schema_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
