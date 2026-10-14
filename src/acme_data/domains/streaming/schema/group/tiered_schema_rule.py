"""Tiered schema rules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredSchemaRuleStatus(StrEnum):
    """Where a tiered schema rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredSchemaRule:
    """The record of a tiered schema rule and its current status."""

    code: str
    label: str
    ends_at: int
    priority: int
    cost: float
    contact_email: str
    description: str
    status: TieredSchemaRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSchemaRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredSchemaRuleStatus) -> bool:
        match self.status:
            case TieredSchemaRuleStatus.OPEN:
                return next_ == TieredSchemaRuleStatus.RESOLVED
            case TieredSchemaRuleStatus.IN_REVIEW:
                match next_:
                    case TieredSchemaRuleStatus.RESOLVED | TieredSchemaRuleStatus.REOPENED:
                        return True
                return False
            case TieredSchemaRuleStatus.RESOLVED:
                return next_ == TieredSchemaRuleStatus.REOPENED or next_ == TieredSchemaRuleStatus.ARCHIVED
            case TieredSchemaRuleStatus.REOPENED:
                return next_ == TieredSchemaRuleStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredSchemaRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schema rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(float(self.priority) - self.cost, 2)

    def copy(self) -> TieredSchemaRule:
        return TieredSchemaRule(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            priority=self.priority,
            cost=self.cost,
            contact_email=self.contact_email,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_schema_rule(code: str, label: str) -> TieredSchemaRule:
    """Starts a tiered schema rule in status open."""
    return TieredSchemaRule(
        code=code,
        label=label,
        ends_at=0,
        priority=0,
        cost=0.0,
        contact_email="",
        description="",
        status=TieredSchemaRuleStatus.OPEN,
    )


class TieredSchemaRuleRule(Protocol):
    """A rule a tiered schema rule must pass. Check returns its problems, or none."""

    def check(self, item: TieredSchemaRule) -> list[str]: ...


@dataclass
class TieredSchemaRuleDescriptionLengthRule:
    max_length: int

    def check(self, item: TieredSchemaRule) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaRuleRequiredDescriptionRule:
    message: str

    def check(self, item: TieredSchemaRule) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaRuleCodeLengthRule:
    max_length: int

    def check(self, item: TieredSchemaRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaRulePriorityRangeRule:
    min: int
    max: int

    def check(self, item: TieredSchemaRule) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSchemaRuleRequiredLabelRule:
    message: str

    def check(self, item: TieredSchemaRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaRuleAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: TieredSchemaRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is inconsistent"]
        return []


@dataclass
class TieredSchemaRuleValidator:
    """Runs every rule of a tiered schema rule."""

    rules: list[TieredSchemaRuleRule]

    def validate(self, item: TieredSchemaRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredSchemaRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSchemaRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schema_rule_validator() -> TieredSchemaRuleValidator:
    return TieredSchemaRuleValidator(
        rules=[TieredSchemaRuleDescriptionLengthRule(max_length=1000), TieredSchemaRuleRequiredDescriptionRule(message="tiered schema rule needs this field"), TieredSchemaRuleCodeLengthRule(max_length=32), TieredSchemaRulePriorityRangeRule(min=255, max=86400), TieredSchemaRuleRequiredLabelRule(message="tiered schema rule needs an entry"), TieredSchemaRuleAllowedContactEmailRule(allowed=["global", "regional", "fallback"])],
    )


class TieredSchemaRuleStore(Protocol):
    """Keeps tiered schema rules by code."""

    def find(self, code: str) -> TieredSchemaRule | None: ...

    def save(self, item: TieredSchemaRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSchemaRule]: ...


@dataclass
class MemoryTieredSchemaRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSchemaRule]
    order: list[str]

    def find(self, code: str) -> TieredSchemaRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSchemaRule) -> None:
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

    def list(self) -> list[TieredSchemaRule]:
        out: list[TieredSchemaRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schema_rule_store() -> TieredSchemaRuleStore:
    return MemoryTieredSchemaRuleStore(items={}, order=[])


@dataclass
class CachedTieredSchemaRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSchemaRuleStore
    entries: dict[str, TieredSchemaRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSchemaRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSchemaRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSchemaRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSchemaRule]:
        return self.inner.list()


def new_cached_tiered_schema_rule_store(
    inner: MemoryTieredSchemaRuleStore,
    ttl: int,
    clock: Clock,
) -> TieredSchemaRuleStore:
    return CachedTieredSchemaRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredSchemaRuleQuery:
    """Selects tiered schema rules. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSchemaRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSchemaRule]) -> list[TieredSchemaRule]:
        matched: list[TieredSchemaRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schema_rules(store: TieredSchemaRuleStore, query: TieredSchemaRuleQuery) -> list[TieredSchemaRule]:
    return query.apply(store.list())


@dataclass
class TieredSchemaRuleView:
    """How screens and exports show a tiered schema rule."""

    code: str
    label: str
    ends_at: str
    priority: str
    cost: str
    contact_email_text: str
    description: str
    status_label: str


def to_tiered_schema_rule_view(item: TieredSchemaRule) -> TieredSchemaRuleView:
    return TieredSchemaRuleView(
        code=truncate(item.code, 64),
        label=item.label,
        ends_at=str(item.ends_at),
        priority=str(item.priority),
        cost=format(item.cost, ".2f"),
        contact_email_text=truncate(item.contact_email, 80),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_schema_rule_views(items: list[TieredSchemaRule]) -> list[TieredSchemaRuleView]:
    views: list[TieredSchemaRuleView] = []
    for item in items:
        views.append(to_tiered_schema_rule_view(item))
    return views


def sum_tiered_schema_rule_view(view: TieredSchemaRuleView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_priority = int(view.priority)
    parsed_cost = float(view.cost)
    return float(parsed_ends_at) + float(parsed_priority) + parsed_cost


@dataclass
class TieredSchemaRuleReport:
    """Totals of tiered schema rules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_tiered_schema_rule_report(
    title: str,
    items: list[TieredSchemaRule],
    clock: Clock,
) -> TieredSchemaRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredSchemaRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredSchemaRuleDesk:
    """Moves tiered schema rules through their life cycle and keeps a journal of what it did."""

    store: TieredSchemaRuleStore
    validator: TieredSchemaRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schema rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredSchemaRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schema rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredSchemaRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_tiered_schema_rule_desk(store: TieredSchemaRuleStore, clock: Clock) -> TieredSchemaRuleDesk:
    return TieredSchemaRuleDesk(
        store=store,
        validator=default_tiered_schema_rule_validator(),
        clock=clock,
        journal=[],
    )


def tiered_schema_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4542.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4542.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_schema_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
