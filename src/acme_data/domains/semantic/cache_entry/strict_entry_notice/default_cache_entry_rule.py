"""Default cache entry rules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultCacheEntryRuleStatus(StrEnum):
    """Where a default cache entry rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultCacheEntryRule:
    """A default cache entry rule as the cache entry team keeps it."""

    code: str
    label: str
    owner_team: str
    notes: str
    grace_days: int
    score: float
    accuracy: float
    dataset_id: str
    ends_at: int
    starts_at: int
    window_days: int
    status: DefaultCacheEntryRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCacheEntryRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultCacheEntryRuleStatus) -> bool:
        match self.status:
            case DefaultCacheEntryRuleStatus.DRAFT:
                return next_ == DefaultCacheEntryRuleStatus.ACTIVE or next_ == DefaultCacheEntryRuleStatus.CLOSED
            case DefaultCacheEntryRuleStatus.PENDING:
                match next_:
                    case DefaultCacheEntryRuleStatus.ACTIVE | DefaultCacheEntryRuleStatus.SUSPENDED:
                        return True
                return False
            case DefaultCacheEntryRuleStatus.ACTIVE:
                match next_:
                    case DefaultCacheEntryRuleStatus.SUSPENDED | DefaultCacheEntryRuleStatus.CLOSED:
                        return True
                return False
            case DefaultCacheEntryRuleStatus.SUSPENDED:
                match next_:
                    case DefaultCacheEntryRuleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultCacheEntryRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cache entry rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_total(self) -> float:
        return round(self.score - float(self.ends_at), 2)

    def copy(self) -> DefaultCacheEntryRule:
        return DefaultCacheEntryRule(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            notes=self.notes,
            grace_days=self.grace_days,
            score=self.score,
            accuracy=self.accuracy,
            dataset_id=self.dataset_id,
            ends_at=self.ends_at,
            starts_at=self.starts_at,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_cache_entry_rule(code: str, label: str) -> DefaultCacheEntryRule:
    """Starts a default cache entry rule in status draft."""
    return DefaultCacheEntryRule(
        code=code,
        label=label,
        owner_team="",
        notes="",
        grace_days=0,
        score=0.0,
        accuracy=0.0,
        dataset_id="",
        ends_at=0,
        starts_at=0,
        window_days=0,
        status=DefaultCacheEntryRuleStatus.DRAFT,
    )


class DefaultCacheEntryRuleRule(Protocol):
    """A rule a default cache entry rule must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCacheEntryRule) -> list[str]: ...


@dataclass
class DefaultCacheEntryRuleCodePrefixRule:
    prefix: str

    def check(self, item: DefaultCacheEntryRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultCacheEntryRuleRequiredCodeRule:
    message: str

    def check(self, item: DefaultCacheEntryRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCacheEntryRuleWindowRule:
    max_span: int

    def check(self, item: DefaultCacheEntryRule) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class DefaultCacheEntryRuleValidator:
    """Runs every rule of a default cache entry rule."""

    rules: list[DefaultCacheEntryRuleRule]

    def validate(self, item: DefaultCacheEntryRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCacheEntryRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCacheEntryRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cache_entry_rule_validator() -> DefaultCacheEntryRuleValidator:
    return DefaultCacheEntryRuleValidator(
        rules=[DefaultCacheEntryRuleCodePrefixRule(prefix="X"), DefaultCacheEntryRuleRequiredCodeRule(message="default cache entry rule needs a value"), DefaultCacheEntryRuleWindowRule(max_span=3600)],
    )


class DefaultCacheEntryRuleStore(Protocol):
    """Keeps default cache entry rules by code."""

    def find(self, code: str) -> DefaultCacheEntryRule | None: ...

    def save(self, item: DefaultCacheEntryRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCacheEntryRule]: ...


@dataclass
class MemoryDefaultCacheEntryRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCacheEntryRule]
    order: list[str]

    def find(self, code: str) -> DefaultCacheEntryRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCacheEntryRule) -> None:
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

    def list(self) -> list[DefaultCacheEntryRule]:
        out: list[DefaultCacheEntryRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cache_entry_rule_store() -> DefaultCacheEntryRuleStore:
    return MemoryDefaultCacheEntryRuleStore(items={}, order=[])


@dataclass
class CachedDefaultCacheEntryRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCacheEntryRuleStore
    entries: dict[str, DefaultCacheEntryRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCacheEntryRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCacheEntryRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCacheEntryRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCacheEntryRule]:
        return self.inner.list()


def new_cached_default_cache_entry_rule_store(
    inner: MemoryDefaultCacheEntryRuleStore,
    ttl: int,
    clock: Clock,
) -> DefaultCacheEntryRuleStore:
    return CachedDefaultCacheEntryRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCacheEntryRuleQuery:
    """Selects default cache entry rules. Empty fields match all."""

    owner_team: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCacheEntryRule) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCacheEntryRule]) -> list[DefaultCacheEntryRule]:
        matched: list[DefaultCacheEntryRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cache_entry_rules(
    store: DefaultCacheEntryRuleStore,
    query: DefaultCacheEntryRuleQuery,
) -> list[DefaultCacheEntryRule]:
    return query.apply(store.list())


class DefaultCacheEntryRuleModifier(Protocol):
    """One step of the default cache entry rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCacheEntryRule, value: float) -> float: ...


@dataclass
class RoundingDefaultCacheEntryRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultCacheEntryRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamDefaultCacheEntryRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: DefaultCacheEntryRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultCacheEntryRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCacheEntryRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCacheEntryRuleEngine:
    """Runs the default cache entry rule steps in order and keeps a trace of each."""

    steps: list[DefaultCacheEntryRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultCacheEntryRule) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultCacheEntryRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_cache_entry_rule_engine(flags: Registry) -> DefaultCacheEntryRuleEngine:
    return DefaultCacheEntryRuleEngine(
        steps=[RoundingDefaultCacheEntryRuleAdjuster(step=0.25), OwnerTeamDefaultCacheEntryRuleAdjuster(factors={"online": 0.7, "east": 1.33}), FlaggedDefaultCacheEntryRuleAdjuster(flags=flags, flag="default-cache-entry-rule-legacy", percent=-6.5)],
        trace=[],
        floor=2.2,
        ceiling=62246.1,
    )


@dataclass
class DefaultCacheEntryRuleView:
    """How screens and exports show a default cache entry rule."""

    code: str
    label: str
    owner_team: str
    notes: str
    grace_days: str
    score: str
    accuracy_text: str
    dataset_id: str
    ends_at: str
    starts_at_text: str
    window_days: str
    status_label: str


def to_default_cache_entry_rule_view(item: DefaultCacheEntryRule) -> DefaultCacheEntryRuleView:
    return DefaultCacheEntryRuleView(
        code=item.code,
        label=item.label,
        owner_team=truncate(item.owner_team, 80),
        notes=item.notes,
        grace_days=str(item.grace_days),
        score=format(item.score, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        dataset_id=item.dataset_id,
        ends_at=str(item.ends_at),
        starts_at_text=str(item.starts_at),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_default_cache_entry_rule_views(items: list[DefaultCacheEntryRule]) -> list[DefaultCacheEntryRuleView]:
    views: list[DefaultCacheEntryRuleView] = []
    for item in items:
        views.append(to_default_cache_entry_rule_view(item))
    return views


def sum_default_cache_entry_rule_view(view: DefaultCacheEntryRuleView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_score = float(view.score)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_grace_days) + parsed_score + parsed_accuracy


@dataclass
class DefaultCacheEntryRuleReport:
    """Totals of default cache entry rules by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_default_cache_entry_rule_report(
    title: str,
    items: list[DefaultCacheEntryRule],
    clock: Clock,
) -> DefaultCacheEntryRuleReport:
    groups: dict[str, list[DefaultCacheEntryRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultCacheEntryRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return DefaultCacheEntryRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultCacheEntryRuleCoordinator:
    """Moves default cache entry rules through their life cycle and keeps a journal of what it did."""

    store: DefaultCacheEntryRuleStore
    validator: DefaultCacheEntryRuleValidator
    clock: Clock
    journal: list[str]
    engine: DefaultCacheEntryRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cache entry rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCacheEntryRuleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cache entry rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCacheEntryRuleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cache entry rule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_default_cache_entry_rule_coordinator(
    store: DefaultCacheEntryRuleStore,
    clock: Clock,
    flags: Registry,
) -> DefaultCacheEntryRuleCoordinator:
    return DefaultCacheEntryRuleCoordinator(
        store=store,
        validator=default_default_cache_entry_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_default_cache_entry_rule_engine(flags),
    )


def default_cache_entry_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12186.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12186.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_cache_entry_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
