"""Regional classification ledgers: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalClassificationLedgerStatus(StrEnum):
    """Where a regional classification ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalClassificationLedger:
    """One regional classification ledger, with what the planners need to act on it."""

    code: str
    title: str
    attempts: int
    threshold: float
    capacity: int
    expires_at: int
    contact_email: str
    partition: str
    source: str
    category: str
    status: RegionalClassificationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalClassificationLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalClassificationLedgerStatus) -> bool:
        match self.status:
            case RegionalClassificationLedgerStatus.NEW:
                match next_:
                    case RegionalClassificationLedgerStatus.DONE:
                        return True
                return False
            case RegionalClassificationLedgerStatus.QUEUED:
                match next_:
                    case RegionalClassificationLedgerStatus.DONE | RegionalClassificationLedgerStatus.FAILED:
                        return True
                return False
            case RegionalClassificationLedgerStatus.RUNNING:
                match next_:
                    case RegionalClassificationLedgerStatus.DONE | RegionalClassificationLedgerStatus.FAILED:
                        return True
                return False
            case RegionalClassificationLedgerStatus.DONE:
                match next_:
                    case RegionalClassificationLedgerStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalClassificationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional classification ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_value(self) -> float:
        return round(float(self.attempts) * self.threshold, 2)

    def copy(self) -> RegionalClassificationLedger:
        return RegionalClassificationLedger(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            threshold=self.threshold,
            capacity=self.capacity,
            expires_at=self.expires_at,
            contact_email=self.contact_email,
            partition=self.partition,
            source=self.source,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_classification_ledger(code: str, title: str) -> RegionalClassificationLedger:
    """Starts a regional classification ledger in status new."""
    return RegionalClassificationLedger(
        code=code,
        title=title,
        attempts=0,
        threshold=0.0,
        capacity=0,
        expires_at=0,
        contact_email="",
        partition="",
        source="",
        category="",
        status=RegionalClassificationLedgerStatus.NEW,
    )


class RegionalClassificationLedgerRule(Protocol):
    """A rule a regional classification ledger must pass. Check returns its problems, or none."""

    def check(self, item: RegionalClassificationLedger) -> list[str]: ...


@dataclass
class RegionalClassificationLedgerExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalClassificationLedger) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class RegionalClassificationLedgerRequiredContactEmailRule:
    message: str

    def check(self, item: RegionalClassificationLedger) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalClassificationLedgerAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: RegionalClassificationLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is stale"]
        return []


@dataclass
class RegionalClassificationLedgerCodePrefixRule:
    prefix: str

    def check(self, item: RegionalClassificationLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalClassificationLedgerRequiredTitleRule:
    message: str

    def check(self, item: RegionalClassificationLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalClassificationLedgerValidator:
    """Runs every rule of a regional classification ledger."""

    rules: list[RegionalClassificationLedgerRule]

    def validate(self, item: RegionalClassificationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalClassificationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalClassificationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_classification_ledger_validator() -> RegionalClassificationLedgerValidator:
    return RegionalClassificationLedgerValidator(
        rules=[RegionalClassificationLedgerExpiresAtRangeRule(min=16, max=32), RegionalClassificationLedgerRequiredContactEmailRule(message="regional classification ledger needs an entry"), RegionalClassificationLedgerAllowedCategoryRule(allowed=["global", "default"]), RegionalClassificationLedgerCodePrefixRule(prefix="Q"), RegionalClassificationLedgerRequiredTitleRule(message="regional classification ledger needs this field")],
    )


class RegionalClassificationLedgerStore(Protocol):
    """Keeps regional classification ledgers by code."""

    def find(self, code: str) -> RegionalClassificationLedger | None: ...

    def save(self, item: RegionalClassificationLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalClassificationLedger]: ...


@dataclass
class MemoryRegionalClassificationLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalClassificationLedger]
    order: list[str]

    def find(self, code: str) -> RegionalClassificationLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalClassificationLedger) -> None:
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

    def list(self) -> list[RegionalClassificationLedger]:
        out: list[RegionalClassificationLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_classification_ledger_store() -> RegionalClassificationLedgerStore:
    return MemoryRegionalClassificationLedgerStore(items={}, order=[])


@dataclass
class CachedRegionalClassificationLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalClassificationLedgerStore
    entries: dict[str, RegionalClassificationLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalClassificationLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalClassificationLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalClassificationLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalClassificationLedger]:
        return self.inner.list()


def new_cached_regional_classification_ledger_store(
    inner: MemoryRegionalClassificationLedgerStore,
    ttl: int,
    clock: Clock,
) -> RegionalClassificationLedgerStore:
    return CachedRegionalClassificationLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalClassificationLedgerQuery:
    """Selects regional classification ledgers. Empty fields match all."""

    source: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalClassificationLedger) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalClassificationLedger]) -> list[RegionalClassificationLedger]:
        matched: list[RegionalClassificationLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_classification_ledgers(
    store: RegionalClassificationLedgerStore,
    query: RegionalClassificationLedgerQuery,
) -> list[RegionalClassificationLedger]:
    return query.apply(store.list())


class RegionalClassificationLedgerModifier(Protocol):
    """One step of the regional classification ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalClassificationLedger, value: float) -> float: ...


@dataclass
class CapRegionalClassificationLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalClassificationLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalClassificationLedgerAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: RegionalClassificationLedger, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class PercentRegionalClassificationLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalClassificationLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceRegionalClassificationLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: RegionalClassificationLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRegionalClassificationLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalClassificationLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalClassificationLedgerEngine:
    """Runs the regional classification ledger steps in order and keeps a trace of each."""

    steps: list[RegionalClassificationLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalClassificationLedger) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalClassificationLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_classification_ledger_engine() -> RegionalClassificationLedgerEngine:
    return RegionalClassificationLedgerEngine(
        steps=[CapRegionalClassificationLedgerAdjuster(cap=28142.0), RegionalClassificationLedgerAttemptsOffsetAdjuster(weight=1.07), PercentRegionalClassificationLedgerAdjuster(percent=-0.3), SourceRegionalClassificationLedgerAdjuster(factors={"south": 1.16, "retail": 1.34}), MinimumRegionalClassificationLedgerAdjuster(minimum=2.4)],
        trace=[],
        floor=1.0,
        ceiling=85052.4,
    )


@dataclass
class RegionalClassificationLedgerView:
    """How screens and exports show a regional classification ledger."""

    code_text: str
    title: str
    attempts: str
    threshold: str
    capacity: str
    expires_at: str
    contact_email_text: str
    partition: str
    source_text: str
    category: str
    status_label: str


def to_regional_classification_ledger_view(item: RegionalClassificationLedger) -> RegionalClassificationLedgerView:
    return RegionalClassificationLedgerView(
        code_text=item.code,
        title=item.title,
        attempts=str(item.attempts),
        threshold=format(item.threshold, ".2f"),
        capacity=str(item.capacity),
        expires_at=str(item.expires_at),
        contact_email_text=truncate(item.contact_email, 120),
        partition=item.partition,
        source_text=item.source,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_regional_classification_ledger_views(
    items: list[RegionalClassificationLedger],
) -> list[RegionalClassificationLedgerView]:
    views: list[RegionalClassificationLedgerView] = []
    for item in items:
        views.append(to_regional_classification_ledger_view(item))
    return views


def sum_regional_classification_ledger_view(view: RegionalClassificationLedgerView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_threshold = float(view.threshold)
    parsed_capacity = int(view.capacity)
    return float(parsed_attempts) + parsed_threshold + float(parsed_capacity)


@dataclass
class RegionalClassificationLedgerReport:
    """Totals of regional classification ledgers by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_regional_classification_ledger_report(
    title: str,
    items: list[RegionalClassificationLedger],
    clock: Clock,
) -> RegionalClassificationLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalClassificationLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalClassificationLedgerManager:
    """Moves regional classification ledgers through their life cycle and keeps a journal of what it did."""

    store: RegionalClassificationLedgerStore
    validator: RegionalClassificationLedgerValidator
    clock: Clock
    journal: list[str]
    engine: RegionalClassificationLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional classification ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalClassificationLedgerStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional classification ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalClassificationLedgerStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional classification ledger {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_regional_classification_ledger_manager(
    store: RegionalClassificationLedgerStore,
    clock: Clock,
) -> RegionalClassificationLedgerManager:
    return RegionalClassificationLedgerManager(
        store=store,
        validator=default_regional_classification_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_classification_ledger_engine(),
    )


def merge_regional_classification_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_classification_ledger(score: float) -> str:
    """Names the band a regional classification ledger score falls in."""
    if score < 80.0:
        return "ok"
    if score < 90.0:
        return "elevated"
    return "high"


def normalize_regional_classification_ledger_code(code: str) -> str:
    """Puts a regional classification ledger code in its canonical RCL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCL-"):
        return clean
    return f"RCL-{clean.replace(' ', '-')}"


def regional_classification_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
