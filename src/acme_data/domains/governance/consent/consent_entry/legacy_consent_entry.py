"""Legacy consent entries: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyConsentEntryStatus(StrEnum):
    """Where a legacy consent entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyConsentEntry:
    """A legacy consent entry as the consent team keeps it."""

    code: str
    label: str
    owner_team: str
    freshness_hours: int
    approved: bool
    revision: int
    drift: float
    watermark: int
    batch_size: int
    status: LegacyConsentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConsentEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyConsentEntryStatus) -> bool:
        match self.status:
            case LegacyConsentEntryStatus.DRAFT:
                return next_ == LegacyConsentEntryStatus.SUSPENDED
            case LegacyConsentEntryStatus.PENDING:
                match next_:
                    case LegacyConsentEntryStatus.ACTIVE | LegacyConsentEntryStatus.CLOSED:
                        return True
                return False
            case LegacyConsentEntryStatus.ACTIVE:
                match next_:
                    case LegacyConsentEntryStatus.CLOSED:
                        return True
                return False
            case LegacyConsentEntryStatus.SUSPENDED:
                match next_:
                    case LegacyConsentEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyConsentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy consent entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(self.drift * float(self.batch_size), 2)

    def copy(self) -> LegacyConsentEntry:
        return LegacyConsentEntry(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            revision=self.revision,
            drift=self.drift,
            watermark=self.watermark,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_consent_entry(code: str, label: str) -> LegacyConsentEntry:
    """Starts a legacy consent entry in status draft."""
    return LegacyConsentEntry(
        code=code,
        label=label,
        owner_team="",
        freshness_hours=0,
        approved=False,
        revision=0,
        drift=0.0,
        watermark=0,
        batch_size=0,
        status=LegacyConsentEntryStatus.DRAFT,
    )


class LegacyConsentEntryRule(Protocol):
    """A rule a legacy consent entry must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConsentEntry) -> list[str]: ...


@dataclass
class LegacyConsentEntryApprovedGuardRule:
    limit: int

    def check(self, item: LegacyConsentEntry) -> list[str]:
        if item.approved and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while approved"]
        return []


@dataclass
class LegacyConsentEntryDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyConsentEntry) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyConsentEntryWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: LegacyConsentEntry) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyConsentEntryLabelLengthRule:
    max_length: int

    def check(self, item: LegacyConsentEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyConsentEntryValidator:
    """Runs every rule of a legacy consent entry."""

    rules: list[LegacyConsentEntryRule]

    def validate(self, item: LegacyConsentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyConsentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConsentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_consent_entry_validator() -> LegacyConsentEntryValidator:
    return LegacyConsentEntryValidator(
        rules=[LegacyConsentEntryApprovedGuardRule(limit=64), LegacyConsentEntryDriftRangeRule(min=5.0, max=2114.6), LegacyConsentEntryWatermarkRangeRule(min=80, max=1000), LegacyConsentEntryLabelLengthRule(max_length=32)],
    )


class LegacyConsentEntryStore(Protocol):
    """Keeps legacy consent entries by code."""

    def find(self, code: str) -> LegacyConsentEntry | None: ...

    def save(self, item: LegacyConsentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyConsentEntry]: ...


@dataclass
class MemoryLegacyConsentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyConsentEntry]
    order: list[str]

    def find(self, code: str) -> LegacyConsentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyConsentEntry) -> None:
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

    def list(self) -> list[LegacyConsentEntry]:
        out: list[LegacyConsentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_consent_entry_store() -> LegacyConsentEntryStore:
    return MemoryLegacyConsentEntryStore(items={}, order=[])


@dataclass
class CachedLegacyConsentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyConsentEntryStore
    entries: dict[str, LegacyConsentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyConsentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyConsentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyConsentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyConsentEntry]:
        return self.inner.list()


def new_cached_legacy_consent_entry_store(
    inner: MemoryLegacyConsentEntryStore,
    ttl: int,
    clock: Clock,
) -> LegacyConsentEntryStore:
    return CachedLegacyConsentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyConsentEntryQuery:
    """Selects legacy consent entries. Empty fields match all."""

    owner_team: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyConsentEntry) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyConsentEntry]) -> list[LegacyConsentEntry]:
        matched: list[LegacyConsentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_consent_entries(
    store: LegacyConsentEntryStore,
    query: LegacyConsentEntryQuery,
) -> list[LegacyConsentEntry]:
    return query.apply(store.list())


class LegacyConsentEntryAdjuster(Protocol):
    """One step of the legacy consent entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyConsentEntry, value: float) -> float: ...


@dataclass
class CapLegacyConsentEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyConsentEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyConsentEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyConsentEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLegacyConsentEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyConsentEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLegacyConsentEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyConsentEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyConsentEntryEngine:
    """Runs the legacy consent entry steps in order and keeps a trace of each."""

    steps: list[LegacyConsentEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyConsentEntry) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyConsentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_consent_entry_engine() -> LegacyConsentEntryEngine:
    return LegacyConsentEntryEngine(
        steps=[CapLegacyConsentEntryAdjuster(cap=49193.0), PercentLegacyConsentEntryAdjuster(percent=23.8), MinimumLegacyConsentEntryAdjuster(minimum=11.3), RoundingLegacyConsentEntryAdjuster(step=5.0)],
        trace=[],
        floor=3.6,
        ceiling=90014.4,
    )


@dataclass
class LegacyConsentEntryReport:
    """Totals of legacy consent entries by owner team."""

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


def build_legacy_consent_entry_report(
    title: str,
    items: list[LegacyConsentEntry],
    clock: Clock,
) -> LegacyConsentEntryReport:
    groups: dict[str, list[LegacyConsentEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyConsentEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return LegacyConsentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyConsentEntryCoordinator:
    """Moves legacy consent entries through their life cycle and keeps a journal of what it did."""

    store: LegacyConsentEntryStore
    validator: LegacyConsentEntryValidator
    clock: Clock
    journal: list[str]
    engine: LegacyConsentEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy consent entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyConsentEntryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy consent entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyConsentEntryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy consent entry {code} not found")
        result = self.engine.evaluate(item)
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


def new_legacy_consent_entry_coordinator(
    store: LegacyConsentEntryStore,
    clock: Clock,
) -> LegacyConsentEntryCoordinator:
    return LegacyConsentEntryCoordinator(
        store=store,
        validator=default_legacy_consent_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_consent_entry_engine(),
    )


def normalize_legacy_consent_entry_code(code: str) -> str:
    """Puts a legacy consent entry code in its canonical LCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCE-"):
        return clean
    return f"LCE-{clean.replace(' ', '-')}"


def legacy_consent_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
