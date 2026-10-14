"""Strict incident entries: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictIncidentEntryStatus(StrEnum):
    """Where a strict incident entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictIncidentEntry:
    """A strict incident entry. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    null_ratio: float
    job_id: str
    notes: str
    status: StrictIncidentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictIncidentEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictIncidentEntryStatus) -> bool:
        match self.status:
            case StrictIncidentEntryStatus.CREATED:
                return next_ == StrictIncidentEntryStatus.VALIDATED or next_ == StrictIncidentEntryStatus.RETIRED
            case StrictIncidentEntryStatus.VALIDATED:
                match next_:
                    case StrictIncidentEntryStatus.RETIRED:
                        return True
                return False
            case StrictIncidentEntryStatus.PUBLISHED:
                return next_ == StrictIncidentEntryStatus.RETIRED
        return False

    def move_to(self, next_: StrictIncidentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict incident entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> StrictIncidentEntry:
        return StrictIncidentEntry(
            code=self.code,
            name=self.name,
            visible=self.visible,
            null_ratio=self.null_ratio,
            job_id=self.job_id,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_incident_entry(code: str, name: str) -> StrictIncidentEntry:
    """Starts a strict incident entry in status created."""
    return StrictIncidentEntry(
        code=code,
        name=name,
        visible=False,
        null_ratio=0.0,
        job_id="",
        notes="",
        status=StrictIncidentEntryStatus.CREATED,
    )


class StrictIncidentEntryRule(Protocol):
    """A rule a strict incident entry must pass. Check returns its problems, or none."""

    def check(self, item: StrictIncidentEntry) -> list[str]: ...


@dataclass
class StrictIncidentEntryRequiredNameRule:
    message: str

    def check(self, item: StrictIncidentEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictIncidentEntryRequiredCodeRule:
    message: str

    def check(self, item: StrictIncidentEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictIncidentEntryNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StrictIncidentEntry) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class StrictIncidentEntryCodePrefixRule:
    prefix: str

    def check(self, item: StrictIncidentEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictIncidentEntryAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: StrictIncidentEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is stale"]
        return []


@dataclass
class StrictIncidentEntryVisibleGuardRule:
    limit: float

    def check(self, item: StrictIncidentEntry) -> list[str]:
        if item.visible and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while visible"]
        return []


@dataclass
class StrictIncidentEntryValidator:
    """Runs every rule of a strict incident entry."""

    rules: list[StrictIncidentEntryRule]

    def validate(self, item: StrictIncidentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictIncidentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictIncidentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_incident_entry_validator() -> StrictIncidentEntryValidator:
    return StrictIncidentEntryValidator(
        rules=[StrictIncidentEntryRequiredNameRule(message="strict incident entry needs this field"), StrictIncidentEntryRequiredCodeRule(message="strict incident entry needs an entry"), StrictIncidentEntryNullRatioRangeRule(min=9.5, max=1566.1), StrictIncidentEntryCodePrefixRule(prefix="OPS"), StrictIncidentEntryAllowedJobIdRule(allowed=["batched"]), StrictIncidentEntryVisibleGuardRule(limit=5.4)],
    )


class StrictIncidentEntryStore(Protocol):
    """Keeps strict incident entries by code."""

    def find(self, code: str) -> StrictIncidentEntry | None: ...

    def save(self, item: StrictIncidentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictIncidentEntry]: ...


@dataclass
class MemoryStrictIncidentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictIncidentEntry]
    order: list[str]

    def find(self, code: str) -> StrictIncidentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictIncidentEntry) -> None:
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

    def list(self) -> list[StrictIncidentEntry]:
        out: list[StrictIncidentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_incident_entry_store() -> StrictIncidentEntryStore:
    return MemoryStrictIncidentEntryStore(items={}, order=[])


@dataclass
class CachedStrictIncidentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictIncidentEntryStore
    entries: dict[str, StrictIncidentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictIncidentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictIncidentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictIncidentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictIncidentEntry]:
        return self.inner.list()


def new_cached_strict_incident_entry_store(
    inner: MemoryStrictIncidentEntryStore,
    ttl: int,
    clock: Clock,
) -> StrictIncidentEntryStore:
    return CachedStrictIncidentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictIncidentEntryQuery:
    """Selects strict incident entries. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictIncidentEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictIncidentEntry]) -> list[StrictIncidentEntry]:
        matched: list[StrictIncidentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_incident_entries(
    store: StrictIncidentEntryStore,
    query: StrictIncidentEntryQuery,
) -> list[StrictIncidentEntry]:
    return query.apply(store.list())


class StrictIncidentEntryStep(Protocol):
    """One step of the strict incident entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictIncidentEntry, value: float) -> float: ...


@dataclass
class TieredStrictIncidentEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictIncidentEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameStrictIncidentEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictIncidentEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumStrictIncidentEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictIncidentEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStrictIncidentEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictIncidentEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStrictIncidentEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictIncidentEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictIncidentEntryEngine:
    """Runs the strict incident entry steps in order and keeps a trace of each."""

    steps: list[StrictIncidentEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictIncidentEntry) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictIncidentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_incident_entry_engine() -> StrictIncidentEntryEngine:
    return StrictIncidentEntryEngine(
        steps=[TieredStrictIncidentEntryAdjuster(bounds=[2650.0, 5978.0, 7471.0], rates=[1.06, 1.12, 1.15]), NameStrictIncidentEntryAdjuster(factors={"online": 1.37, "north": 0.97, "east": 1.21}), MinimumStrictIncidentEntryAdjuster(minimum=31.5), RoundingStrictIncidentEntryAdjuster(step=0.05), CapStrictIncidentEntryAdjuster(cap=41092.0)],
        trace=[],
        floor=1.6,
        ceiling=66037.5,
    )


@dataclass
class StrictIncidentEntryReport:
    """Totals of strict incident entries by name."""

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


def build_strict_incident_entry_report(
    title: str,
    items: list[StrictIncidentEntry],
    clock: Clock,
) -> StrictIncidentEntryReport:
    groups: dict[str, list[StrictIncidentEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictIncidentEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StrictIncidentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictIncidentEntryManager:
    """Moves strict incident entries through their life cycle and keeps a journal of what it did."""

    store: StrictIncidentEntryStore
    validator: StrictIncidentEntryValidator
    clock: Clock
    journal: list[str]
    engine: StrictIncidentEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict incident entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictIncidentEntryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict incident entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictIncidentEntryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict incident entry {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_strict_incident_entry_manager(store: StrictIncidentEntryStore, clock: Clock) -> StrictIncidentEntryManager:
    return StrictIncidentEntryManager(
        store=store,
        validator=default_strict_incident_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_incident_entry_engine(),
    )


def merge_strict_incident_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_strict_incident_entry(score: float) -> str:
    """Names the band a strict incident entry score falls in."""
    if score < 88.7:
        return "critical"
    if score < 90.5:
        return "minimal"
    if score < 98.5:
        return "watch"
    return "low"
