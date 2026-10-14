"""Strict consent rules: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictConsentRuleStatus(StrEnum):
    """Where a strict consent rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictConsentRule:
    """A strict consent rule as the consent team keeps it."""

    code: str
    label: str
    created_at: int
    margin: float
    freshness_hours: int
    budget: float
    status: StrictConsentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConsentRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictConsentRuleStatus) -> bool:
        match self.status:
            case StrictConsentRuleStatus.PLANNED:
                match next_:
                    case StrictConsentRuleStatus.SCHEDULED | StrictConsentRuleStatus.CANCELLED:
                        return True
                return False
            case StrictConsentRuleStatus.SCHEDULED:
                return next_ == StrictConsentRuleStatus.CANCELLED
            case StrictConsentRuleStatus.IN_PROGRESS:
                match next_:
                    case StrictConsentRuleStatus.COMPLETED:
                        return True
                return False
            case StrictConsentRuleStatus.COMPLETED:
                match next_:
                    case StrictConsentRuleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictConsentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict consent rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'strict consent rule'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.budget + float(self.created_at), 2)

    def copy(self) -> StrictConsentRule:
        return StrictConsentRule(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            margin=self.margin,
            freshness_hours=self.freshness_hours,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_consent_rule(code: str, label: str) -> StrictConsentRule:
    """Starts a strict consent rule in status planned."""
    return StrictConsentRule(
        code=code,
        label=label,
        created_at=0,
        margin=0.0,
        freshness_hours=0,
        budget=0.0,
        status=StrictConsentRuleStatus.PLANNED,
    )


class StrictConsentRuleRule(Protocol):
    """A rule a strict consent rule must pass. Check returns its problems, or none."""

    def check(self, item: StrictConsentRule) -> list[str]: ...


@dataclass
class StrictConsentRuleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictConsentRule) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictConsentRuleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: StrictConsentRule) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictConsentRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictConsentRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class StrictConsentRuleMarginRangeRule:
    min: float
    max: float

    def check(self, item: StrictConsentRule) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class StrictConsentRuleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: StrictConsentRule) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class StrictConsentRuleRequiredCodeRule:
    message: str

    def check(self, item: StrictConsentRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConsentRuleValidator:
    """Runs every rule of a strict consent rule."""

    rules: list[StrictConsentRuleRule]

    def validate(self, item: StrictConsentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictConsentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConsentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_consent_rule_validator() -> StrictConsentRuleValidator:
    return StrictConsentRuleValidator(
        rules=[StrictConsentRuleCreatedAtRangeRule(min=32, max=80), StrictConsentRuleBudgetRangeRule(min=9.2, max=503.4), StrictConsentRuleAllowedCodeRule(allowed=["capped", "fallback", "regional"]), StrictConsentRuleMarginRangeRule(min=8.5, max=2544.7), StrictConsentRuleFreshnessHoursRangeRule(min=3600, max=86400), StrictConsentRuleRequiredCodeRule(message="strict consent rule needs an entry")],
    )


class StrictConsentRuleStore(Protocol):
    """Keeps strict consent rules by code."""

    def find(self, code: str) -> StrictConsentRule | None: ...

    def save(self, item: StrictConsentRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConsentRule]: ...


@dataclass
class MemoryStrictConsentRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConsentRule]
    order: list[str]

    def find(self, code: str) -> StrictConsentRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConsentRule) -> None:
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

    def list(self) -> list[StrictConsentRule]:
        out: list[StrictConsentRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_consent_rule_store() -> StrictConsentRuleStore:
    return MemoryStrictConsentRuleStore(items={}, order=[])


@dataclass
class CachedStrictConsentRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConsentRuleStore
    entries: dict[str, StrictConsentRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConsentRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConsentRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConsentRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConsentRule]:
        return self.inner.list()


def new_cached_strict_consent_rule_store(
    inner: MemoryStrictConsentRuleStore,
    ttl: int,
    clock: Clock,
) -> StrictConsentRuleStore:
    return CachedStrictConsentRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StrictConsentRuleQuery:
    """Selects strict consent rules. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConsentRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConsentRule]) -> list[StrictConsentRule]:
        matched: list[StrictConsentRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_consent_rules(
    store: StrictConsentRuleStore,
    query: StrictConsentRuleQuery,
) -> list[StrictConsentRule]:
    return query.apply(store.list())


@dataclass
class StrictConsentRuleReport:
    """Totals of strict consent rules by label."""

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


def build_strict_consent_rule_report(
    title: str,
    items: list[StrictConsentRule],
    clock: Clock,
) -> StrictConsentRuleReport:
    groups: dict[str, list[StrictConsentRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictConsentRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return StrictConsentRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictConsentRuleService:
    """Moves strict consent rules through their life cycle and keeps a journal of what it did."""

    store: StrictConsentRuleStore
    validator: StrictConsentRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consent rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictConsentRuleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consent rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictConsentRuleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_strict_consent_rule_service(store: StrictConsentRuleStore, clock: Clock) -> StrictConsentRuleService:
    return StrictConsentRuleService(
        store=store,
        validator=default_strict_consent_rule_validator(),
        clock=clock,
        journal=[],
    )


def classify_strict_consent_rule(score: float) -> str:
    """Names the band a strict consent rule score falls in."""
    if score < 17.8:
        return "ok"
    if score < 51.3:
        return "high"
    return "elevated"


def strict_consent_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def strict_consent_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
