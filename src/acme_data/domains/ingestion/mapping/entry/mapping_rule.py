"""Mapping rules: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.segment.sync_run_agreement import (
    SyncRunAgreement,
    normalize_sync_run_agreement_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class MappingRuleStatus(StrEnum):
    """Where a mapping rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MappingRule:
    """A mapping rule as the mapping team keeps it."""

    code: str
    title: str
    grace_days: int
    starts_at: int
    category: str
    drift: float
    updated_at: int
    created_at: int
    status: MappingRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MappingRuleStatus) -> bool:
        match self.status:
            case MappingRuleStatus.PROPOSED:
                match next_:
                    case MappingRuleStatus.APPROVED | MappingRuleStatus.WITHDRAWN:
                        return True
                return False
            case MappingRuleStatus.APPROVED:
                return next_ == MappingRuleStatus.REJECTED or next_ == MappingRuleStatus.WITHDRAWN
            case MappingRuleStatus.REJECTED:
                match next_:
                    case MappingRuleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MappingRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.created_at) - float(self.updated_at), 2)

    def copy(self) -> MappingRule:
        return MappingRule(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            starts_at=self.starts_at,
            category=self.category,
            drift=self.drift,
            updated_at=self.updated_at,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_mapping_rule(code: str, title: str) -> MappingRule:
    """Starts a mapping rule in status proposed."""
    return MappingRule(
        code=code,
        title=title,
        grace_days=0,
        starts_at=0,
        category="",
        drift=0.0,
        updated_at=0,
        created_at=0,
        status=MappingRuleStatus.PROPOSED,
    )


class MappingRuleRule(Protocol):
    """A rule a mapping rule must pass. Check returns its problems, or none."""

    def check(self, item: MappingRule) -> list[str]: ...


@dataclass
class MappingRuleTitleLengthRule:
    max_length: int

    def check(self, item: MappingRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingRuleGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: MappingRule) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class MappingRuleCategoryLengthRule:
    max_length: int

    def check(self, item: MappingRule) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingRuleValidator:
    """Runs every rule of a mapping rule."""

    rules: list[MappingRuleRule]

    def validate(self, item: MappingRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_rule_validator() -> MappingRuleValidator:
    return MappingRuleValidator(
        rules=[MappingRuleTitleLengthRule(max_length=120), MappingRuleGraceDaysRangeRule(min=16, max=32), MappingRuleCategoryLengthRule(max_length=86400)],
    )


class MappingRuleStore(Protocol):
    """Keeps mapping rules by code."""

    def find(self, code: str) -> MappingRule | None: ...

    def save(self, item: MappingRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingRule]: ...


@dataclass
class MemoryMappingRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingRule]
    order: list[str]

    def find(self, code: str) -> MappingRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingRule) -> None:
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

    def list(self) -> list[MappingRule]:
        out: list[MappingRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_rule_store() -> MappingRuleStore:
    return MemoryMappingRuleStore(items={}, order=[])


@dataclass
class CachedMappingRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingRuleStore
    entries: dict[str, MappingRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingRule]:
        return self.inner.list()


def new_cached_mapping_rule_store(inner: MemoryMappingRuleStore, ttl: int, clock: Clock) -> MappingRuleStore:
    return CachedMappingRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingRuleQuery:
    """Selects mapping rules. Empty fields match all."""

    category: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingRule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingRule]) -> list[MappingRule]:
        matched: list[MappingRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_rules(store: MappingRuleStore, query: MappingRuleQuery) -> list[MappingRule]:
    return query.apply(store.list())


class MappingRuleAdjuster(Protocol):
    """One step of the mapping rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingRule, value: float) -> float: ...


@dataclass
class PercentMappingRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MappingRuleStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: MappingRule, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CapMappingRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryMappingRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: MappingRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMappingRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MappingRuleEngine:
    """Runs the mapping rule steps in order and keeps a trace of each."""

    steps: list[MappingRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MappingRule) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[MappingRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_mapping_rule_engine() -> MappingRuleEngine:
    return MappingRuleEngine(
        steps=[PercentMappingRuleAdjuster(percent=1.3), MappingRuleStartsAtOffsetAdjuster(weight=1.81), CapMappingRuleAdjuster(cap=21049.0), CategoryMappingRuleAdjuster(factors={"online": 0.99, "north": 0.76, "east": 1.27}), TieredMappingRuleAdjuster(bounds=[8811.0, 9944.0], rates=[1.18, 1.18])],
        trace=[],
        floor=1.0,
        ceiling=78585.8,
    )


@dataclass
class MappingRuleWorkflow:
    """Moves mapping rules through their life cycle and keeps a journal of what it did."""

    store: MappingRuleStore
    validator: MappingRuleValidator
    clock: Clock
    journal: list[str]
    engine: MappingRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping rule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_mapping_rule_workflow(store: MappingRuleStore, clock: Clock) -> MappingRuleWorkflow:
    return MappingRuleWorkflow(
        store=store,
        validator=default_mapping_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_rule_engine(),
    )


def mapping_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11234.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11234.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_mapping_rule_code(code: str) -> str:
    """Puts a mapping rule code in its canonical MR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MR-"):
        return clean
    return f"MR-{clean.replace(' ', '-')}"


def summarize_sync_run_agreements_for_rule(items: list[SyncRunAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_mapping_rules_from_agreement(items: list[SyncRunAgreement]) -> list[MappingRule]:
    out: list[MappingRule] = []
    for item in items:
        derived = new_mapping_rule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_mapping_rule(item: MappingRule) -> str:
    return normalize_sync_run_agreement_code(item.code)
