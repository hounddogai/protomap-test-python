"""Certification entries: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.slot.certification_draft import (
    CertificationDraft,
    normalize_certification_draft_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationEntryStatus(StrEnum):
    """Where a certification entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CertificationEntry:
    """The record of a certification entry and its current status."""

    code: str
    title: str
    column: str
    discount: float
    batch_size: int
    bytes_scanned: int
    feature_name: str
    margin: float
    created_at: int
    tags: list[str]
    status: CertificationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CertificationEntryStatus) -> bool:
        match self.status:
            case CertificationEntryStatus.NEW:
                match next_:
                    case CertificationEntryStatus.FAILED:
                        return True
                return False
            case CertificationEntryStatus.QUEUED:
                return next_ == CertificationEntryStatus.RUNNING
            case CertificationEntryStatus.RUNNING:
                return next_ == CertificationEntryStatus.DONE or next_ == CertificationEntryStatus.FAILED
            case CertificationEntryStatus.DONE:
                match next_:
                    case CertificationEntryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(self.discount * float(self.created_at), 2)

    def copy(self) -> CertificationEntry:
        return CertificationEntry(
            code=self.code,
            title=self.title,
            column=self.column,
            discount=self.discount,
            batch_size=self.batch_size,
            bytes_scanned=self.bytes_scanned,
            feature_name=self.feature_name,
            margin=self.margin,
            created_at=self.created_at,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_certification_entry(code: str, title: str) -> CertificationEntry:
    """Starts a certification entry in status new."""
    return CertificationEntry(
        code=code,
        title=title,
        column="",
        discount=0.0,
        batch_size=0,
        bytes_scanned=0,
        feature_name="",
        margin=0.0,
        created_at=0,
        tags=[],
        status=CertificationEntryStatus.NEW,
    )


class CertificationEntryRule(Protocol):
    """A rule a certification entry must pass. Check returns its problems, or none."""

    def check(self, item: CertificationEntry) -> list[str]: ...


@dataclass
class CertificationEntryBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CertificationEntry) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class CertificationEntryRequiredFeatureNameRule:
    message: str

    def check(self, item: CertificationEntry) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationEntryAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: CertificationEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is inconsistent"]
        return []


@dataclass
class CertificationEntryDiscountRangeRule:
    min: float
    max: float

    def check(self, item: CertificationEntry) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class CertificationEntryValidator:
    """Runs every rule of a certification entry."""

    rules: list[CertificationEntryRule]

    def validate(self, item: CertificationEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_entry_validator() -> CertificationEntryValidator:
    return CertificationEntryValidator(
        rules=[CertificationEntryBytesScannedRangeRule(min=16, max=32), CertificationEntryRequiredFeatureNameRule(message="certification entry needs a value"), CertificationEntryAllowedFeatureNameRule(allowed=["capped"]), CertificationEntryDiscountRangeRule(min=0.7, max=570.8)],
    )


class CertificationEntryStore(Protocol):
    """Keeps certification entries by code."""

    def find(self, code: str) -> CertificationEntry | None: ...

    def save(self, item: CertificationEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationEntry]: ...


@dataclass
class MemoryCertificationEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationEntry]
    order: list[str]

    def find(self, code: str) -> CertificationEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationEntry) -> None:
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

    def list(self) -> list[CertificationEntry]:
        out: list[CertificationEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_entry_store() -> CertificationEntryStore:
    return MemoryCertificationEntryStore(items={}, order=[])


@dataclass
class CachedCertificationEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationEntryStore
    entries: dict[str, CertificationEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationEntry]:
        return self.inner.list()


def new_cached_certification_entry_store(
    inner: MemoryCertificationEntryStore,
    ttl: int,
    clock: Clock,
) -> CertificationEntryStore:
    return CachedCertificationEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationEntryQuery:
    """Selects certification entries. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationEntry]) -> list[CertificationEntry]:
        matched: list[CertificationEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_entries(
    store: CertificationEntryStore,
    query: CertificationEntryQuery,
) -> list[CertificationEntry]:
    return query.apply(store.list())


class CertificationEntryAdjuster(Protocol):
    """One step of the certification entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationEntry, value: float) -> float: ...


@dataclass
class TitleCertificationEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CertificationEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCertificationEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CertificationEntryDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: CertificationEntry, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class RoundingCertificationEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationEntryEngine:
    """Runs the certification entry steps in order and keeps a trace of each."""

    steps: list[CertificationEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CertificationEntry) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[CertificationEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_certification_entry_engine() -> CertificationEntryEngine:
    return CertificationEntryEngine(
        steps=[TitleCertificationEntryAdjuster(factors={"east": 1.08, "south": 0.73}), CapCertificationEntryAdjuster(cap=37345.0), CertificationEntryDiscountOffsetAdjuster(weight=1.26), RoundingCertificationEntryAdjuster(step=0.5)],
        trace=[],
        floor=3.6,
        ceiling=12392.8,
    )


@dataclass
class CertificationEntryReport:
    """Totals of certification entries by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_certification_entry_report(
    title: str,
    items: list[CertificationEntry],
    clock: Clock,
) -> CertificationEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return CertificationEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationEntryCoordinator:
    """Moves certification entries through their life cycle and keeps a journal of what it did."""

    store: CertificationEntryStore
    validator: CertificationEntryValidator
    clock: Clock
    journal: list[str]
    engine: CertificationEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationEntryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationEntryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification entry {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_certification_entry_coordinator(
    store: CertificationEntryStore,
    clock: Clock,
) -> CertificationEntryCoordinator:
    return CertificationEntryCoordinator(
        store=store,
        validator=default_certification_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_entry_engine(),
    )


def normalize_certification_entry_code(code: str) -> str:
    """Puts a certification entry code in its canonical CE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CE-"):
        return clean
    return f"CE-{clean.replace(' ', '-')}"


def certification_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def certification_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86084.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86084.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_certification_drafts_for_entry(items: list[CertificationDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_certification_entries_from_draft(items: list[CertificationDraft]) -> list[CertificationEntry]:
    out: list[CertificationEntry] = []
    for item in items:
        derived = new_certification_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_certification_entry(item: CertificationEntry) -> str:
    return normalize_certification_draft_code(item.code)
