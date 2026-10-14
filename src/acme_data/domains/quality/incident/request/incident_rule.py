"""Incident rules: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.preference.check_run_record import normalize_check_run_record_code
from acme_data.domains.quality.check_run.preference.tiered_check_run_request import TieredCheckRunRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentRuleStatus(StrEnum):
    """Where a incident rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IncidentRule:
    """The record of a incident rule and its current status."""

    code: str
    label: str
    budget: float
    starts_at: int
    category: str
    revision: int
    maximum: float
    weight: float
    priority: int
    status: IncidentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentRuleStatus) -> bool:
        match self.status:
            case IncidentRuleStatus.CREATED:
                match next_:
                    case IncidentRuleStatus.PUBLISHED:
                        return True
                return False
            case IncidentRuleStatus.VALIDATED:
                return next_ == IncidentRuleStatus.RETIRED
            case IncidentRuleStatus.PUBLISHED:
                return next_ == IncidentRuleStatus.RETIRED
        return False

    def move_to(self, next_: IncidentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.starts_at) - self.weight, 2)

    def copy(self) -> IncidentRule:
        return IncidentRule(
            code=self.code,
            label=self.label,
            budget=self.budget,
            starts_at=self.starts_at,
            category=self.category,
            revision=self.revision,
            maximum=self.maximum,
            weight=self.weight,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_incident_rule(code: str, label: str) -> IncidentRule:
    """Starts a incident rule in status created."""
    return IncidentRule(
        code=code,
        label=label,
        budget=0.0,
        starts_at=0,
        category="",
        revision=0,
        maximum=0.0,
        weight=0.0,
        priority=0,
        status=IncidentRuleStatus.CREATED,
    )


class IncidentRuleRule(Protocol):
    """A rule a incident rule must pass. Check returns its problems, or none."""

    def check(self, item: IncidentRule) -> list[str]: ...


@dataclass
class IncidentRuleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: IncidentRule) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class IncidentRuleCodePrefixRule:
    prefix: str

    def check(self, item: IncidentRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentRuleRequiredCategoryRule:
    message: str

    def check(self, item: IncidentRule) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentRuleCategoryLengthRule:
    max_length: int

    def check(self, item: IncidentRule) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentRuleValidator:
    """Runs every rule of a incident rule."""

    rules: list[IncidentRuleRule]

    def validate(self, item: IncidentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_rule_validator() -> IncidentRuleValidator:
    return IncidentRuleValidator(
        rules=[IncidentRuleStartsAtRangeRule(min=64, max=3600), IncidentRuleCodePrefixRule(prefix="OPS"), IncidentRuleRequiredCategoryRule(message="incident rule needs an entry"), IncidentRuleCategoryLengthRule(max_length=3600)],
    )


class IncidentRuleStore(Protocol):
    """Keeps incident rules by code."""

    def find(self, code: str) -> IncidentRule | None: ...

    def save(self, item: IncidentRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentRule]: ...


@dataclass
class MemoryIncidentRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentRule]
    order: list[str]

    def find(self, code: str) -> IncidentRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentRule) -> None:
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

    def list(self) -> list[IncidentRule]:
        out: list[IncidentRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_rule_store() -> IncidentRuleStore:
    return MemoryIncidentRuleStore(items={}, order=[])


@dataclass
class CachedIncidentRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentRuleStore
    entries: dict[str, IncidentRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentRule]:
        return self.inner.list()


def new_cached_incident_rule_store(inner: MemoryIncidentRuleStore, ttl: int, clock: Clock) -> IncidentRuleStore:
    return CachedIncidentRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentRuleQuery:
    """Selects incident rules. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentRule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentRule]) -> list[IncidentRule]:
        matched: list[IncidentRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_rules(store: IncidentRuleStore, query: IncidentRuleQuery) -> list[IncidentRule]:
    return query.apply(store.list())


class IncidentRuleFactor(Protocol):
    """One step of the incident rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentRule, value: float) -> float: ...


@dataclass
class CapIncidentRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentIncidentRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingIncidentRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryIncidentRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: IncidentRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IncidentRuleEngine:
    """Runs the incident rule steps in order and keeps a trace of each."""

    steps: list[IncidentRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentRule) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_rule_engine() -> IncidentRuleEngine:
    return IncidentRuleEngine(
        steps=[CapIncidentRuleAdjuster(cap=46396.0), PercentIncidentRuleAdjuster(percent=6.5), RoundingIncidentRuleAdjuster(step=0.5), CategoryIncidentRuleAdjuster(factors={"north": 0.87, "east": 1.13})],
        trace=[],
        floor=2.6,
        ceiling=19342.0,
    )


@dataclass
class IncidentRuleReport:
    """Totals of incident rules by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_incident_rule_report(title: str, items: list[IncidentRule], clock: Clock) -> IncidentRuleReport:
    groups: dict[str, list[IncidentRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return IncidentRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentRuleManager:
    """Moves incident rules through their life cycle and keeps a journal of what it did."""

    store: IncidentRuleStore
    validator: IncidentRuleValidator
    clock: Clock
    journal: list[str]
    engine: IncidentRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentRuleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentRuleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident rule {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_incident_rule_manager(store: IncidentRuleStore, clock: Clock) -> IncidentRuleManager:
    return IncidentRuleManager(
        store=store,
        validator=default_incident_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_rule_engine(),
    )


def incident_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_incident_rule(score: float) -> str:
    """Names the band a incident rule score falls in."""
    if score < 75.3:
        return "medium"
    if score < 81.0:
        return "high"
    return "low"


def summarize_tiered_check_run_requests_for_rule(items: list[TieredCheckRunRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_incident_rules_from_request(items: list[TieredCheckRunRequest]) -> list[IncidentRule]:
    out: list[IncidentRule] = []
    for item in items:
        derived = new_incident_rule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_incident_rule(item: IncidentRule) -> str:
    return normalize_check_run_record_code(item.code)
