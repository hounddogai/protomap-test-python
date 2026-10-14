"""Quarantine rollups: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineRollupStatus(StrEnum):
    """Where a quarantine rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QuarantineRollup:
    """One quarantine rollup, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    drift: float
    description: str
    status: QuarantineRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QuarantineRollupStatus) -> bool:
        match self.status:
            case QuarantineRollupStatus.NEW:
                return next_ == QuarantineRollupStatus.QUEUED
            case QuarantineRollupStatus.QUEUED:
                return next_ == QuarantineRollupStatus.RUNNING or next_ == QuarantineRollupStatus.DONE
            case QuarantineRollupStatus.RUNNING:
                return next_ == QuarantineRollupStatus.DONE or next_ == QuarantineRollupStatus.FAILED
            case QuarantineRollupStatus.DONE:
                return next_ == QuarantineRollupStatus.FAILED
        return False

    def move_to(self, next_: QuarantineRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.revision) + self.drift, 2)

    def copy(self) -> QuarantineRollup:
        return QuarantineRollup(
            code=self.code,
            label=self.label,
            revision=self.revision,
            drift=self.drift,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_quarantine_rollup(code: str, label: str) -> QuarantineRollup:
    """Starts a quarantine rollup in status new."""
    return QuarantineRollup(
        code=code,
        label=label,
        revision=0,
        drift=0.0,
        description="",
        status=QuarantineRollupStatus.NEW,
    )


class QuarantineRollupRule(Protocol):
    """A rule a quarantine rollup must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineRollup) -> list[str]: ...


@dataclass
class QuarantineRollupAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: QuarantineRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is not allowed"]
        return []


@dataclass
class QuarantineRollupRevisionRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineRollup) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineRollupRequiredCodeRule:
    message: str

    def check(self, item: QuarantineRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineRollupValidator:
    """Runs every rule of a quarantine rollup."""

    rules: list[QuarantineRollupRule]

    def validate(self, item: QuarantineRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_rollup_validator() -> QuarantineRollupValidator:
    return QuarantineRollupValidator(
        rules=[QuarantineRollupAllowedDescriptionRule(allowed=["scheduled", "fallback"]), QuarantineRollupRevisionRangeRule(min=32, max=80), QuarantineRollupRequiredCodeRule(message="quarantine rollup needs a value")],
    )


class QuarantineRollupStore(Protocol):
    """Keeps quarantine rollups by code."""

    def find(self, code: str) -> QuarantineRollup | None: ...

    def save(self, item: QuarantineRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineRollup]: ...


@dataclass
class MemoryQuarantineRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineRollup]
    order: list[str]

    def find(self, code: str) -> QuarantineRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineRollup) -> None:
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

    def list(self) -> list[QuarantineRollup]:
        out: list[QuarantineRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_rollup_store() -> QuarantineRollupStore:
    return MemoryQuarantineRollupStore(items={}, order=[])


@dataclass
class CachedQuarantineRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineRollupStore
    entries: dict[str, QuarantineRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineRollup]:
        return self.inner.list()


def new_cached_quarantine_rollup_store(
    inner: MemoryQuarantineRollupStore,
    ttl: int,
    clock: Clock,
) -> QuarantineRollupStore:
    return CachedQuarantineRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineRollupQuery:
    """Selects quarantine rollups. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineRollup]) -> list[QuarantineRollup]:
        matched: list[QuarantineRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_rollups(store: QuarantineRollupStore, query: QuarantineRollupQuery) -> list[QuarantineRollup]:
    return query.apply(store.list())


class QuarantineRollupModifier(Protocol):
    """One step of the quarantine rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineRollup, value: float) -> float: ...


@dataclass
class LabelQuarantineRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: QuarantineRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumQuarantineRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapQuarantineRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QuarantineRollupEngine:
    """Runs the quarantine rollup steps in order and keeps a trace of each."""

    steps: list[QuarantineRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QuarantineRollup) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[QuarantineRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_quarantine_rollup_engine() -> QuarantineRollupEngine:
    return QuarantineRollupEngine(
        steps=[LabelQuarantineRollupAdjuster(factors={"central": 1.17, "north": 0.84, "east": 1.27}), MinimumQuarantineRollupAdjuster(minimum=47.8), CapQuarantineRollupAdjuster(cap=30401.0)],
        trace=[],
        floor=1.7,
        ceiling=52348.9,
    )


@dataclass
class QuarantineRollupReport:
    """Totals of quarantine rollups by label."""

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


def build_quarantine_rollup_report(
    title: str,
    items: list[QuarantineRollup],
    clock: Clock,
) -> QuarantineRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QuarantineRollupManager:
    """Moves quarantine rollups through their life cycle and keeps a journal of what it did."""

    store: QuarantineRollupStore
    validator: QuarantineRollupValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineRollupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineRollupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine rollup {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_quarantine_rollup_manager(store: QuarantineRollupStore, clock: Clock) -> QuarantineRollupManager:
    return QuarantineRollupManager(
        store=store,
        validator=default_quarantine_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_rollup_engine(),
    )


def quarantine_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_quarantine_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_quarantine_rollup_code(code: str) -> str:
    """Puts a quarantine rollup code in its canonical QR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QR-"):
        return clean
    return f"QR-{clean.replace(' ', '-')}"


def quarantine_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23018.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23018.0:
            break
        spent += amount
        accepted += 1
    return accepted
