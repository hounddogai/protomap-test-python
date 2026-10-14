"""Tiered metric entries: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredMetricEntryStatus(StrEnum):
    """Where a tiered metric entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredMetricEntry:
    """A tiered metric entry. Its code is unique within a tenant."""

    code: str
    label: str
    margin: float
    source: str
    checksum: str
    status: TieredMetricEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMetricEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredMetricEntryStatus) -> bool:
        match self.status:
            case TieredMetricEntryStatus.CREATED:
                match next_:
                    case TieredMetricEntryStatus.VALIDATED | TieredMetricEntryStatus.PUBLISHED:
                        return True
                return False
            case TieredMetricEntryStatus.VALIDATED:
                return next_ == TieredMetricEntryStatus.PUBLISHED
            case TieredMetricEntryStatus.PUBLISHED:
                return next_ == TieredMetricEntryStatus.RETIRED
        return False

    def move_to(self, next_: TieredMetricEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered metric entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> TieredMetricEntry:
        return TieredMetricEntry(
            code=self.code,
            label=self.label,
            margin=self.margin,
            source=self.source,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_metric_entry(code: str, label: str) -> TieredMetricEntry:
    """Starts a tiered metric entry in status created."""
    return TieredMetricEntry(
        code=code,
        label=label,
        margin=0.0,
        source="",
        checksum="",
        status=TieredMetricEntryStatus.CREATED,
    )


class TieredMetricEntryRule(Protocol):
    """A rule a tiered metric entry must pass. Check returns its problems, or none."""

    def check(self, item: TieredMetricEntry) -> list[str]: ...


@dataclass
class TieredMetricEntrySourceLengthRule:
    max_length: int

    def check(self, item: TieredMetricEntry) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMetricEntryMarginRangeRule:
    min: float
    max: float

    def check(self, item: TieredMetricEntry) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredMetricEntryCodeLengthRule:
    max_length: int

    def check(self, item: TieredMetricEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMetricEntryValidator:
    """Runs every rule of a tiered metric entry."""

    rules: list[TieredMetricEntryRule]

    def validate(self, item: TieredMetricEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredMetricEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMetricEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_metric_entry_validator() -> TieredMetricEntryValidator:
    return TieredMetricEntryValidator(
        rules=[TieredMetricEntrySourceLengthRule(max_length=64), TieredMetricEntryMarginRangeRule(min=5.3, max=4157.2), TieredMetricEntryCodeLengthRule(max_length=80)],
    )


class TieredMetricEntryStore(Protocol):
    """Keeps tiered metric entries by code."""

    def find(self, code: str) -> TieredMetricEntry | None: ...

    def save(self, item: TieredMetricEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMetricEntry]: ...


@dataclass
class MemoryTieredMetricEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMetricEntry]
    order: list[str]

    def find(self, code: str) -> TieredMetricEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMetricEntry) -> None:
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

    def list(self) -> list[TieredMetricEntry]:
        out: list[TieredMetricEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_metric_entry_store() -> TieredMetricEntryStore:
    return MemoryTieredMetricEntryStore(items={}, order=[])


@dataclass
class CachedTieredMetricEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMetricEntryStore
    entries: dict[str, TieredMetricEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMetricEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMetricEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMetricEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMetricEntry]:
        return self.inner.list()


def new_cached_tiered_metric_entry_store(
    inner: MemoryTieredMetricEntryStore,
    ttl: int,
    clock: Clock,
) -> TieredMetricEntryStore:
    return CachedTieredMetricEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredMetricEntryQuery:
    """Selects tiered metric entries. Empty fields match all."""

    source: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMetricEntry) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMetricEntry]) -> list[TieredMetricEntry]:
        matched: list[TieredMetricEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_metric_entries(
    store: TieredMetricEntryStore,
    query: TieredMetricEntryQuery,
) -> list[TieredMetricEntry]:
    return query.apply(store.list())


class TieredMetricEntryModifier(Protocol):
    """One step of the tiered metric entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMetricEntry, value: float) -> float: ...


@dataclass
class CapTieredMetricEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredMetricEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredMetricEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredMetricEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredMetricEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredMetricEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredMetricEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredMetricEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTieredMetricEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredMetricEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredMetricEntryEngine:
    """Runs the tiered metric entry steps in order and keeps a trace of each."""

    steps: list[TieredMetricEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredMetricEntry) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[TieredMetricEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_metric_entry_engine(flags: Registry) -> TieredMetricEntryEngine:
    return TieredMetricEntryEngine(
        steps=[CapTieredMetricEntryAdjuster(cap=25679.0), PercentTieredMetricEntryAdjuster(percent=13.2), FlaggedTieredMetricEntryAdjuster(flags=flags, flag="tiered-metric-entry-scheduled", percent=-1.8), RoundingTieredMetricEntryAdjuster(step=5.0), TieredTieredMetricEntryAdjuster(bounds=[817.0, 2858.0, 9063.0], rates=[1.11, 0.97, 1.12])],
        trace=[],
        floor=2.0,
        ceiling=63653.0,
    )


@dataclass
class TieredMetricEntryView:
    """How screens and exports show a tiered metric entry."""

    code_text: str
    label: str
    margin_text: str
    source_text: str
    checksum: str
    status_label: str


def to_tiered_metric_entry_view(item: TieredMetricEntry) -> TieredMetricEntryView:
    return TieredMetricEntryView(
        code_text=item.code,
        label=item.label,
        margin_text=format(item.margin, ".2f"),
        source_text=item.source,
        checksum=truncate(item.checksum, 80),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_metric_entry_views(items: list[TieredMetricEntry]) -> list[TieredMetricEntryView]:
    views: list[TieredMetricEntryView] = []
    for item in items:
        views.append(to_tiered_metric_entry_view(item))
    return views


def sum_tiered_metric_entry_view(view: TieredMetricEntryView) -> float:
    parsed_margin = float(view.margin_text)
    return parsed_margin


@dataclass
class TieredMetricEntryService:
    """Moves tiered metric entries through their life cycle and keeps a journal of what it did."""

    store: TieredMetricEntryStore
    validator: TieredMetricEntryValidator
    clock: Clock
    journal: list[str]
    engine: TieredMetricEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered metric entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredMetricEntryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered metric entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredMetricEntryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered metric entry {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_tiered_metric_entry_service(
    store: TieredMetricEntryStore,
    clock: Clock,
    flags: Registry,
) -> TieredMetricEntryService:
    return TieredMetricEntryService(
        store=store,
        validator=default_tiered_metric_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_metric_entry_engine(flags),
    )


def merge_tiered_metric_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_metric_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_tiered_metric_entry_code(code: str) -> str:
    """Puts a tiered metric entry code in its canonical TME- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TME-"):
        return clean
    return f"TME-{clean.replace(' ', '-')}"
