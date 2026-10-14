"""Export thresholds: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.group.notebook_audit import NotebookAudit
from acme_data.domains.notebooks.notebook.group.notebook_group import notebook_group_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportThresholdStatus(StrEnum):
    """Where a export threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExportThreshold:
    """The record of a export threshold and its current status."""

    code: str
    label: str
    notes: str
    expires_at: int
    score: float
    currency: str
    category: str
    attributes: dict[str, str]
    created_at: int
    limit: int
    threshold: float
    status: ExportThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExportThresholdStatus) -> bool:
        match self.status:
            case ExportThresholdStatus.REQUESTED:
                return next_ == ExportThresholdStatus.REVOKED
            case ExportThresholdStatus.GRANTED:
                match next_:
                    case ExportThresholdStatus.REVOKED | ExportThresholdStatus.EXPIRED:
                        return True
                return False
            case ExportThresholdStatus.REVOKED:
                return next_ == ExportThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: ExportThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(float(self.limit) - float(self.created_at), 2)

    def copy(self) -> ExportThreshold:
        return ExportThreshold(
            code=self.code,
            label=self.label,
            notes=self.notes,
            expires_at=self.expires_at,
            score=self.score,
            currency=self.currency,
            category=self.category,
            attributes=self.attributes,
            created_at=self.created_at,
            limit=self.limit,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_export_threshold(code: str, label: str) -> ExportThreshold:
    """Starts a export threshold in status requested."""
    return ExportThreshold(
        code=code,
        label=label,
        notes="",
        expires_at=0,
        score=0.0,
        currency="",
        category="",
        attributes={},
        created_at=0,
        limit=0,
        threshold=0.0,
        status=ExportThresholdStatus.REQUESTED,
    )


class ExportThresholdRule(Protocol):
    """A rule a export threshold must pass. Check returns its problems, or none."""

    def check(self, item: ExportThreshold) -> list[str]: ...


@dataclass
class ExportThresholdScoreRangeRule:
    min: float
    max: float

    def check(self, item: ExportThreshold) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class ExportThresholdLimitRangeRule:
    min: int
    max: int

    def check(self, item: ExportThreshold) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class ExportThresholdRequiredNotesRule:
    message: str

    def check(self, item: ExportThreshold) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportThresholdCurrencyLengthRule:
    max_length: int

    def check(self, item: ExportThreshold) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportThresholdAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: ExportThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is below minimum"]
        return []


@dataclass
class ExportThresholdValidator:
    """Runs every rule of a export threshold."""

    rules: list[ExportThresholdRule]

    def validate(self, item: ExportThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_threshold_validator() -> ExportThresholdValidator:
    return ExportThresholdValidator(
        rules=[ExportThresholdScoreRangeRule(min=5.7, max=3337.7), ExportThresholdLimitRangeRule(min=32, max=64), ExportThresholdRequiredNotesRule(message="export threshold needs an entry"), ExportThresholdCurrencyLengthRule(max_length=64), ExportThresholdAllowedCategoryRule(allowed=["manual"])],
    )


class ExportThresholdStore(Protocol):
    """Keeps export thresholds by code."""

    def find(self, code: str) -> ExportThreshold | None: ...

    def save(self, item: ExportThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportThreshold]: ...


@dataclass
class MemoryExportThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportThreshold]
    order: list[str]

    def find(self, code: str) -> ExportThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportThreshold) -> None:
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

    def list(self) -> list[ExportThreshold]:
        out: list[ExportThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_threshold_store() -> ExportThresholdStore:
    return MemoryExportThresholdStore(items={}, order=[])


@dataclass
class CachedExportThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportThresholdStore
    entries: dict[str, ExportThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportThreshold]:
        return self.inner.list()


def new_cached_export_threshold_store(
    inner: MemoryExportThresholdStore,
    ttl: int,
    clock: Clock,
) -> ExportThresholdStore:
    return CachedExportThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportThresholdQuery:
    """Selects export thresholds. Empty fields match all."""

    category: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportThreshold) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportThreshold]) -> list[ExportThreshold]:
        matched: list[ExportThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_thresholds(store: ExportThresholdStore, query: ExportThresholdQuery) -> list[ExportThreshold]:
    return query.apply(store.list())


class ExportThresholdModifier(Protocol):
    """One step of the export threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportThreshold, value: float) -> float: ...


@dataclass
class CapExportThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExportThresholdScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ExportThreshold, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class MinimumExportThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryExportThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ExportThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExportThresholdEngine:
    """Runs the export threshold steps in order and keeps a trace of each."""

    steps: list[ExportThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExportThreshold) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_export_threshold_engine() -> ExportThresholdEngine:
    return ExportThresholdEngine(
        steps=[CapExportThresholdAdjuster(cap=34758.0), ExportThresholdScoreOffsetAdjuster(weight=0.19), MinimumExportThresholdAdjuster(minimum=28.5), CategoryExportThresholdAdjuster(factors={"retail": 0.79, "south": 1.14})],
        trace=[],
        floor=1.8,
        ceiling=64847.0,
    )


@dataclass
class ExportThresholdReport:
    """Totals of export thresholds by category."""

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


def build_export_threshold_report(title: str, items: list[ExportThreshold], clock: Clock) -> ExportThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ExportThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportThresholdCoordinator:
    """Moves export thresholds through their life cycle and keeps a journal of what it did."""

    store: ExportThresholdStore
    validator: ExportThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ExportThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportThresholdStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportThresholdStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export threshold {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_export_threshold_coordinator(store: ExportThresholdStore, clock: Clock) -> ExportThresholdCoordinator:
    return ExportThresholdCoordinator(
        store=store,
        validator=default_export_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_export_threshold_engine(),
    )


def export_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4661.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4661.0:
            break
        spent += amount
        accepted += 1
    return accepted


def export_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_notebook_audits_for_threshold(items: list[NotebookAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_export_thresholds_from_audit(items: list[NotebookAudit]) -> list[ExportThreshold]:
    out: list[ExportThreshold] = []
    for item in items:
        derived = new_export_threshold(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_export_threshold(item: ExportThreshold) -> str:
    return notebook_group_bucket(item.effective_exposure())
