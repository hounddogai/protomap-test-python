"""Throttle rules: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.claim.adaptive_backfill_manifest import AdaptiveBackfillManifest
from acme_data.domains.ingestion.backfill.claim.batched_backfill_variance import batched_backfill_variance_weight
from acme_data.domains.ingestion.sync_run.score.sync_run_checkpoint import SyncRunCheckpoint
from acme_data.domains.ingestion.sync_run.score.sync_run_score import sync_run_score_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottleRuleStatus(StrEnum):
    """Where a throttle rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ThrottleRule:
    """One throttle rule, with what the planners need to act on it."""

    code: str
    name: str
    bytes_scanned: int
    ceiling: float
    ends_at: int
    status: ThrottleRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ThrottleRuleStatus) -> bool:
        match self.status:
            case ThrottleRuleStatus.OPEN:
                match next_:
                    case ThrottleRuleStatus.ARCHIVED:
                        return True
                return False
            case ThrottleRuleStatus.IN_REVIEW:
                return next_ == ThrottleRuleStatus.RESOLVED
            case ThrottleRuleStatus.RESOLVED:
                return next_ == ThrottleRuleStatus.REOPENED or next_ == ThrottleRuleStatus.ARCHIVED
            case ThrottleRuleStatus.REOPENED:
                return next_ == ThrottleRuleStatus.ARCHIVED
        return False

    def move_to(self, next_: ThrottleRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(self.ceiling + float(self.ends_at), 2)

    def copy(self) -> ThrottleRule:
        return ThrottleRule(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            ceiling=self.ceiling,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_throttle_rule(code: str, name: str) -> ThrottleRule:
    """Starts a throttle rule in status open."""
    return ThrottleRule(
        code=code,
        name=name,
        bytes_scanned=0,
        ceiling=0.0,
        ends_at=0,
        status=ThrottleRuleStatus.OPEN,
    )


class ThrottleRuleRule(Protocol):
    """A rule a throttle rule must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleRule) -> list[str]: ...


@dataclass
class ThrottleRuleAllowedNameRule:
    allowed: list[str]

    def check(self, item: ThrottleRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class ThrottleRuleRequiredNameRule:
    message: str

    def check(self, item: ThrottleRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleRuleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleRule) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleRuleValidator:
    """Runs every rule of a throttle rule."""

    rules: list[ThrottleRuleRule]

    def validate(self, item: ThrottleRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_rule_validator() -> ThrottleRuleValidator:
    return ThrottleRuleValidator(
        rules=[ThrottleRuleAllowedNameRule(allowed=["legacy"]), ThrottleRuleRequiredNameRule(message="throttle rule needs a value"), ThrottleRuleEndsAtRangeRule(min=64, max=64)],
    )


class ThrottleRuleStore(Protocol):
    """Keeps throttle rules by code."""

    def find(self, code: str) -> ThrottleRule | None: ...

    def save(self, item: ThrottleRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleRule]: ...


@dataclass
class MemoryThrottleRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleRule]
    order: list[str]

    def find(self, code: str) -> ThrottleRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleRule) -> None:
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

    def list(self) -> list[ThrottleRule]:
        out: list[ThrottleRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_rule_store() -> ThrottleRuleStore:
    return MemoryThrottleRuleStore(items={}, order=[])


@dataclass
class CachedThrottleRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleRuleStore
    entries: dict[str, ThrottleRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleRule]:
        return self.inner.list()


def new_cached_throttle_rule_store(inner: MemoryThrottleRuleStore, ttl: int, clock: Clock) -> ThrottleRuleStore:
    return CachedThrottleRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleRuleQuery:
    """Selects throttle rules. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleRule]) -> list[ThrottleRule]:
        matched: list[ThrottleRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_rules(store: ThrottleRuleStore, query: ThrottleRuleQuery) -> list[ThrottleRule]:
    return query.apply(store.list())


class ThrottleRuleModifier(Protocol):
    """One step of the throttle rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleRule, value: float) -> float: ...


@dataclass
class FlaggedThrottleRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredThrottleRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameThrottleRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ThrottleRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ThrottleRuleEngine:
    """Runs the throttle rule steps in order and keeps a trace of each."""

    steps: list[ThrottleRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ThrottleRule) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_throttle_rule_engine(flags: Registry) -> ThrottleRuleEngine:
    return ThrottleRuleEngine(
        steps=[FlaggedThrottleRuleAdjuster(flags=flags, flag="throttle-rule-strict", percent=4.6), TieredThrottleRuleAdjuster(bounds=[857.0, 8724.0, 9493.0], rates=[1.1, 1.2, 0.98]), NameThrottleRuleAdjuster(factors={"south": 1.08})],
        trace=[],
        floor=0.0,
        ceiling=81040.9,
    )


@dataclass
class ThrottleRuleView:
    """How screens and exports show a throttle rule."""

    code: str
    name: str
    bytes_scanned: str
    ceiling: str
    ends_at: str
    status_label: str


def to_throttle_rule_view(item: ThrottleRule) -> ThrottleRuleView:
    return ThrottleRuleView(
        code=item.code,
        name=item.name,
        bytes_scanned=str(item.bytes_scanned),
        ceiling=format(item.ceiling, ".2f"),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_rule_views(items: list[ThrottleRule]) -> list[ThrottleRuleView]:
    views: list[ThrottleRuleView] = []
    for item in items:
        views.append(to_throttle_rule_view(item))
    return views


def sum_throttle_rule_view(view: ThrottleRuleView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ceiling = float(view.ceiling)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_bytes_scanned) + parsed_ceiling + float(parsed_ends_at)


@dataclass
class ThrottleRuleReport:
    """Totals of throttle rules by name."""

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


def build_throttle_rule_report(title: str, items: list[ThrottleRule], clock: Clock) -> ThrottleRuleReport:
    groups: dict[str, list[ThrottleRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ThrottleRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ThrottleRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ThrottleRuleManager:
    """Moves throttle rules through their life cycle and keeps a journal of what it did."""

    store: ThrottleRuleStore
    validator: ThrottleRuleValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle rule {code} not found")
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


def new_throttle_rule_manager(store: ThrottleRuleStore, clock: Clock, flags: Registry) -> ThrottleRuleManager:
    return ThrottleRuleManager(
        store=store,
        validator=default_throttle_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_rule_engine(flags),
    )


def throttle_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50704.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50704.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_throttle_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def throttle_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_sync_run_checkpoints_for_rule(items: list[SyncRunCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_throttle_rules_from_checkpoint(items: list[SyncRunCheckpoint]) -> list[ThrottleRule]:
    out: list[ThrottleRule] = []
    for item in items:
        derived = new_throttle_rule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_throttle_rule(item: ThrottleRule) -> float:
    return sync_run_score_weight(7, True)


def summarize_adaptive_backfill_manifests_for_rule(items: list[AdaptiveBackfillManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_throttle_rules_from_manifest(items: list[AdaptiveBackfillManifest]) -> list[ThrottleRule]:
    out: list[ThrottleRule] = []
    for item in items:
        derived = new_throttle_rule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_throttle_rule(item: ThrottleRule) -> float:
    return batched_backfill_variance_weight(9, True)
