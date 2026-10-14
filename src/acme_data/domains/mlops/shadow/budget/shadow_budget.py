"""Shadow budgets: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ShadowBudgetStatus(StrEnum):
    """Where a shadow budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ShadowBudget:
    """One shadow budget, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    ends_at: int
    locale: str
    updated_at: int
    quantity: int
    window_days: int
    visible: bool
    budget: float
    margin: float
    status: ShadowBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ShadowBudgetStatus) -> bool:
        match self.status:
            case ShadowBudgetStatus.PROPOSED:
                return next_ == ShadowBudgetStatus.WITHDRAWN
            case ShadowBudgetStatus.APPROVED:
                match next_:
                    case ShadowBudgetStatus.WITHDRAWN:
                        return True
                return False
            case ShadowBudgetStatus.REJECTED:
                match next_:
                    case ShadowBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.quantity) * self.ratio, 2)

    def copy(self) -> ShadowBudget:
        return ShadowBudget(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            ends_at=self.ends_at,
            locale=self.locale,
            updated_at=self.updated_at,
            quantity=self.quantity,
            window_days=self.window_days,
            visible=self.visible,
            budget=self.budget,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_shadow_budget(code: str, label: str) -> ShadowBudget:
    """Starts a shadow budget in status proposed."""
    return ShadowBudget(
        code=code,
        label=label,
        ratio=0.0,
        ends_at=0,
        locale="",
        updated_at=0,
        quantity=0,
        window_days=0,
        visible=False,
        budget=0.0,
        margin=0.0,
        status=ShadowBudgetStatus.PROPOSED,
    )


class ShadowBudgetRule(Protocol):
    """A rule a shadow budget must pass. Check returns its problems, or none."""

    def check(self, item: ShadowBudget) -> list[str]: ...


@dataclass
class ShadowBudgetVisibleGuardRule:
    limit: float

    def check(self, item: ShadowBudget) -> list[str]:
        if item.visible and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while visible"]
        return []


@dataclass
class ShadowBudgetLabelLengthRule:
    max_length: int

    def check(self, item: ShadowBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowBudgetLocaleLengthRule:
    max_length: int

    def check(self, item: ShadowBudget) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowBudgetRatioRangeRule:
    min: float
    max: float

    def check(self, item: ShadowBudget) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ShadowBudgetRequiredLocaleRule:
    message: str

    def check(self, item: ShadowBudget) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowBudgetValidator:
    """Runs every rule of a shadow budget."""

    rules: list[ShadowBudgetRule]

    def validate(self, item: ShadowBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_budget_validator() -> ShadowBudgetValidator:
    return ShadowBudgetValidator(
        rules=[ShadowBudgetVisibleGuardRule(limit=2.2), ShadowBudgetLabelLengthRule(max_length=16), ShadowBudgetLocaleLengthRule(max_length=86400), ShadowBudgetRatioRangeRule(min=3.8, max=2587.4), ShadowBudgetRequiredLocaleRule(message="shadow budget needs an entry")],
    )


class ShadowBudgetStore(Protocol):
    """Keeps shadow budgets by code."""

    def find(self, code: str) -> ShadowBudget | None: ...

    def save(self, item: ShadowBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowBudget]: ...


@dataclass
class MemoryShadowBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowBudget]
    order: list[str]

    def find(self, code: str) -> ShadowBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowBudget) -> None:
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

    def list(self) -> list[ShadowBudget]:
        out: list[ShadowBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_budget_store() -> ShadowBudgetStore:
    return MemoryShadowBudgetStore(items={}, order=[])


@dataclass
class CachedShadowBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowBudgetStore
    entries: dict[str, ShadowBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowBudget]:
        return self.inner.list()


def new_cached_shadow_budget_store(inner: MemoryShadowBudgetStore, ttl: int, clock: Clock) -> ShadowBudgetStore:
    return CachedShadowBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowBudgetQuery:
    """Selects shadow budgets. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowBudget]) -> list[ShadowBudget]:
        matched: list[ShadowBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_budgets(store: ShadowBudgetStore, query: ShadowBudgetQuery) -> list[ShadowBudget]:
    return query.apply(store.list())


@dataclass
class ShadowBudgetReport:
    """Totals of shadow budgets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_shadow_budget_report(title: str, items: list[ShadowBudget], clock: Clock) -> ShadowBudgetReport:
    groups: dict[str, list[ShadowBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ShadowBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return ShadowBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowBudgetCoordinator:
    """Moves shadow budgets through their life cycle and keeps a journal of what it did."""

    store: ShadowBudgetStore
    validator: ShadowBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowBudgetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowBudgetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_shadow_budget_coordinator(store: ShadowBudgetStore, clock: Clock) -> ShadowBudgetCoordinator:
    return ShadowBudgetCoordinator(
        store=store,
        validator=default_shadow_budget_validator(),
        clock=clock,
        journal=[],
    )


def shadow_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def shadow_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
