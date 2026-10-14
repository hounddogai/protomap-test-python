"""Adaptive steward slots: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_preference.batched_glossary_term_score import (
    BatchedGlossaryTermScore,
)
from acme_data.domains.catalogops.glossary_term.term_preference.regional_glossary_term_budget import (
    normalize_regional_glossary_term_budget_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveStewardSlotStatus(StrEnum):
    """Where a adaptive steward slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveStewardSlot:
    """One adaptive steward slot, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    quantity: int
    unit: str
    region: str
    status: AdaptiveStewardSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveStewardSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveStewardSlotStatus) -> bool:
        match self.status:
            case AdaptiveStewardSlotStatus.REQUESTED:
                match next_:
                    case AdaptiveStewardSlotStatus.REVOKED:
                        return True
                return False
            case AdaptiveStewardSlotStatus.GRANTED:
                match next_:
                    case AdaptiveStewardSlotStatus.REVOKED | AdaptiveStewardSlotStatus.EXPIRED:
                        return True
                return False
            case AdaptiveStewardSlotStatus.REVOKED:
                return next_ == AdaptiveStewardSlotStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveStewardSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive steward slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> AdaptiveStewardSlot:
        return AdaptiveStewardSlot(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            quantity=self.quantity,
            unit=self.unit,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_steward_slot(code: str, title: str) -> AdaptiveStewardSlot:
    """Starts a adaptive steward slot in status requested."""
    return AdaptiveStewardSlot(
        code=code,
        title=title,
        reviewer="",
        quantity=0,
        unit="",
        region="",
        status=AdaptiveStewardSlotStatus.REQUESTED,
    )


class AdaptiveStewardSlotRule(Protocol):
    """A rule a adaptive steward slot must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveStewardSlot) -> list[str]: ...


@dataclass
class AdaptiveStewardSlotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveStewardSlot) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveStewardSlotRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveStewardSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStewardSlotAllowedRegionRule:
    allowed: list[str]

    def check(self, item: AdaptiveStewardSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is duplicated"]
        return []


@dataclass
class AdaptiveStewardSlotRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveStewardSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStewardSlotRequiredReviewerRule:
    message: str

    def check(self, item: AdaptiveStewardSlot) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStewardSlotTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveStewardSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStewardSlotValidator:
    """Runs every rule of a adaptive steward slot."""

    rules: list[AdaptiveStewardSlotRule]

    def validate(self, item: AdaptiveStewardSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveStewardSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveStewardSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_steward_slot_validator() -> AdaptiveStewardSlotValidator:
    return AdaptiveStewardSlotValidator(
        rules=[AdaptiveStewardSlotQuantityRangeRule(min=16, max=86400), AdaptiveStewardSlotRequiredCodeRule(message="adaptive steward slot needs an entry"), AdaptiveStewardSlotAllowedRegionRule(allowed=[]), AdaptiveStewardSlotRequiredTitleRule(message="adaptive steward slot needs this field"), AdaptiveStewardSlotRequiredReviewerRule(message="adaptive steward slot needs an entry"), AdaptiveStewardSlotTitleLengthRule(max_length=64)],
    )


class AdaptiveStewardSlotStore(Protocol):
    """Keeps adaptive steward slots by code."""

    def find(self, code: str) -> AdaptiveStewardSlot | None: ...

    def save(self, item: AdaptiveStewardSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveStewardSlot]: ...


@dataclass
class MemoryAdaptiveStewardSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveStewardSlot]
    order: list[str]

    def find(self, code: str) -> AdaptiveStewardSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveStewardSlot) -> None:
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

    def list(self) -> list[AdaptiveStewardSlot]:
        out: list[AdaptiveStewardSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_steward_slot_store() -> AdaptiveStewardSlotStore:
    return MemoryAdaptiveStewardSlotStore(items={}, order=[])


@dataclass
class CachedAdaptiveStewardSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveStewardSlotStore
    entries: dict[str, AdaptiveStewardSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveStewardSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveStewardSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveStewardSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveStewardSlot]:
        return self.inner.list()


def new_cached_adaptive_steward_slot_store(
    inner: MemoryAdaptiveStewardSlotStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveStewardSlotStore:
    return CachedAdaptiveStewardSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveStewardSlotQuery:
    """Selects adaptive steward slots. Empty fields match all."""

    unit: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveStewardSlot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveStewardSlot]) -> list[AdaptiveStewardSlot]:
        matched: list[AdaptiveStewardSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_steward_slots(
    store: AdaptiveStewardSlotStore,
    query: AdaptiveStewardSlotQuery,
) -> list[AdaptiveStewardSlot]:
    return query.apply(store.list())


@dataclass
class AdaptiveStewardSlotReport:
    """Totals of adaptive steward slots by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_adaptive_steward_slot_report(
    title: str,
    items: list[AdaptiveStewardSlot],
    clock: Clock,
) -> AdaptiveStewardSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveStewardSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveStewardSlotDesk:
    """Moves adaptive steward slots through their life cycle and keeps a journal of what it did."""

    store: AdaptiveStewardSlotStore
    validator: AdaptiveStewardSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive steward slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveStewardSlotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive steward slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveStewardSlotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_adaptive_steward_slot_desk(store: AdaptiveStewardSlotStore, clock: Clock) -> AdaptiveStewardSlotDesk:
    return AdaptiveStewardSlotDesk(
        store=store,
        validator=default_adaptive_steward_slot_validator(),
        clock=clock,
        journal=[],
    )


def normalize_adaptive_steward_slot_code(code: str) -> str:
    """Puts a adaptive steward slot code in its canonical ASS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASS-"):
        return clean
    return f"ASS-{clean.replace(' ', '-')}"


def adaptive_steward_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_batched_glossary_term_scores_for_slot(items: list[BatchedGlossaryTermScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_steward_slots_from_score(items: list[BatchedGlossaryTermScore]) -> list[AdaptiveStewardSlot]:
    out: list[AdaptiveStewardSlot] = []
    for item in items:
        derived = new_adaptive_steward_slot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_adaptive_steward_slot(item: AdaptiveStewardSlot) -> str:
    return normalize_regional_glossary_term_budget_code(item.code)
