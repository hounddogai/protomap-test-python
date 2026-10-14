"""Quarantine mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineMappingStatus(StrEnum):
    """Where a quarantine mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QuarantineMapping:
    """One quarantine mapping, with what the planners need to act on it."""

    code: str
    label: str
    description: str
    sample_rate: float
    feature_name: str
    currency: str
    category: str
    created_at: int
    notes: str
    budget: float
    status: QuarantineMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QuarantineMappingStatus) -> bool:
        match self.status:
            case QuarantineMappingStatus.NEW:
                match next_:
                    case QuarantineMappingStatus.DONE | QuarantineMappingStatus.FAILED:
                        return True
                return False
            case QuarantineMappingStatus.QUEUED:
                match next_:
                    case QuarantineMappingStatus.FAILED:
                        return True
                return False
            case QuarantineMappingStatus.RUNNING:
                return next_ == QuarantineMappingStatus.DONE or next_ == QuarantineMappingStatus.FAILED
            case QuarantineMappingStatus.DONE:
                return next_ == QuarantineMappingStatus.FAILED
        return False

    def move_to(self, next_: QuarantineMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(self.sample_rate - self.budget, 2)

    def copy(self) -> QuarantineMapping:
        return QuarantineMapping(
            code=self.code,
            label=self.label,
            description=self.description,
            sample_rate=self.sample_rate,
            feature_name=self.feature_name,
            currency=self.currency,
            category=self.category,
            created_at=self.created_at,
            notes=self.notes,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_quarantine_mapping(code: str, label: str) -> QuarantineMapping:
    """Starts a quarantine mapping in status new."""
    return QuarantineMapping(
        code=code,
        label=label,
        description="",
        sample_rate=0.0,
        feature_name="",
        currency="",
        category="",
        created_at=0,
        notes="",
        budget=0.0,
        status=QuarantineMappingStatus.NEW,
    )


class QuarantineMappingRule(Protocol):
    """A rule a quarantine mapping must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineMapping) -> list[str]: ...


@dataclass
class QuarantineMappingRequiredLabelRule:
    message: str

    def check(self, item: QuarantineMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineMappingRequiredCodeRule:
    message: str

    def check(self, item: QuarantineMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineMappingBudgetRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineMapping) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineMappingAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: QuarantineMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is expired"]
        return []


@dataclass
class QuarantineMappingRequiredDescriptionRule:
    message: str

    def check(self, item: QuarantineMapping) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineMappingCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineMappingValidator:
    """Runs every rule of a quarantine mapping."""

    rules: list[QuarantineMappingRule]

    def validate(self, item: QuarantineMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_mapping_validator() -> QuarantineMappingValidator:
    return QuarantineMappingValidator(
        rules=[QuarantineMappingRequiredLabelRule(message="quarantine mapping needs this field"), QuarantineMappingRequiredCodeRule(message="quarantine mapping needs an entry"), QuarantineMappingBudgetRangeRule(min=9.4, max=751.9), QuarantineMappingAllowedCategoryRule(allowed=["adaptive", "fallback"]), QuarantineMappingRequiredDescriptionRule(message="quarantine mapping needs this field"), QuarantineMappingCodeLengthRule(max_length=16)],
    )


class QuarantineMappingStore(Protocol):
    """Keeps quarantine mappings by code."""

    def find(self, code: str) -> QuarantineMapping | None: ...

    def save(self, item: QuarantineMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineMapping]: ...


@dataclass
class MemoryQuarantineMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineMapping]
    order: list[str]

    def find(self, code: str) -> QuarantineMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineMapping) -> None:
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

    def list(self) -> list[QuarantineMapping]:
        out: list[QuarantineMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_mapping_store() -> QuarantineMappingStore:
    return MemoryQuarantineMappingStore(items={}, order=[])


@dataclass
class CachedQuarantineMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineMappingStore
    entries: dict[str, QuarantineMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineMapping]:
        return self.inner.list()


def new_cached_quarantine_mapping_store(
    inner: MemoryQuarantineMappingStore,
    ttl: int,
    clock: Clock,
) -> QuarantineMappingStore:
    return CachedQuarantineMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineMappingQuery:
    """Selects quarantine mappings. Empty fields match all."""

    category: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineMapping) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineMapping]) -> list[QuarantineMapping]:
        matched: list[QuarantineMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_mappings(
    store: QuarantineMappingStore,
    query: QuarantineMappingQuery,
) -> list[QuarantineMapping]:
    return query.apply(store.list())


class QuarantineMappingStep(Protocol):
    """One step of the quarantine mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineMapping, value: float) -> float: ...


@dataclass
class CapQuarantineMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryQuarantineMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: QuarantineMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredQuarantineMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QuarantineMappingEngine:
    """Runs the quarantine mapping steps in order and keeps a trace of each."""

    steps: list[QuarantineMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QuarantineMapping) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[QuarantineMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_quarantine_mapping_engine() -> QuarantineMappingEngine:
    return QuarantineMappingEngine(
        steps=[CapQuarantineMappingAdjuster(cap=4721.0), CategoryQuarantineMappingAdjuster(factors={"west": 1.38}), TieredQuarantineMappingAdjuster(bounds=[6434.0, 8555.0], rates=[0.84, 0.97])],
        trace=[],
        floor=3.6,
        ceiling=2328.6,
    )


@dataclass
class QuarantineMappingView:
    """How screens and exports show a quarantine mapping."""

    code: str
    label_text: str
    description: str
    sample_rate: str
    feature_name_text: str
    currency_text: str
    category: str
    created_at: str
    notes: str
    budget_text: str
    status_label: str


def to_quarantine_mapping_view(item: QuarantineMapping) -> QuarantineMappingView:
    return QuarantineMappingView(
        code=item.code,
        label_text=truncate(item.label, 80),
        description=item.description,
        sample_rate=format(item.sample_rate, ".2f"),
        feature_name_text=item.feature_name,
        currency_text=item.currency,
        category=truncate(item.category, 40),
        created_at=str(item.created_at),
        notes=truncate(item.notes, 80),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_mapping_views(items: list[QuarantineMapping]) -> list[QuarantineMappingView]:
    views: list[QuarantineMappingView] = []
    for item in items:
        views.append(to_quarantine_mapping_view(item))
    return views


def sum_quarantine_mapping_view(view: QuarantineMappingView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_created_at = int(view.created_at)
    parsed_budget = float(view.budget_text)
    return parsed_sample_rate + float(parsed_created_at) + parsed_budget


@dataclass
class QuarantineMappingReport:
    """Totals of quarantine mappings by category."""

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


def build_quarantine_mapping_report(
    title: str,
    items: list[QuarantineMapping],
    clock: Clock,
) -> QuarantineMappingReport:
    groups: dict[str, list[QuarantineMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return QuarantineMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QuarantineMappingDesk:
    """Moves quarantine mappings through their life cycle and keeps a journal of what it did."""

    store: QuarantineMappingStore
    validator: QuarantineMappingValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineMappingStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineMappingStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine mapping {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_quarantine_mapping_desk(store: QuarantineMappingStore, clock: Clock) -> QuarantineMappingDesk:
    return QuarantineMappingDesk(
        store=store,
        validator=default_quarantine_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_mapping_engine(),
    )


def merge_quarantine_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def quarantine_mapping_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
