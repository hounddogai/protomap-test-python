"""Tag policy entries: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.batch.certification_batch import (
    CertificationBatch,
    certification_batch_bucket,
)
from acme_data.domains.catalogops.steward.proposal.tiered_steward_slot import (
    TieredStewardSlot,
    classify_tiered_steward_slot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TagPolicyEntryStatus(StrEnum):
    """Where a tag policy entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TagPolicyEntry:
    """The record of a tag policy entry and its current status."""

    code: str
    label: str
    floor_value: float
    visible: bool
    accuracy: float
    attributes: dict[str, str]
    status: TagPolicyEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyEntryStatus) -> bool:
        match self.status:
            case TagPolicyEntryStatus.DRAFT:
                match next_:
                    case TagPolicyEntryStatus.ACTIVE:
                        return True
                return False
            case TagPolicyEntryStatus.PENDING:
                match next_:
                    case TagPolicyEntryStatus.CLOSED:
                        return True
                return False
            case TagPolicyEntryStatus.ACTIVE:
                return next_ == TagPolicyEntryStatus.CLOSED
            case TagPolicyEntryStatus.SUSPENDED:
                match next_:
                    case TagPolicyEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tag policy entry'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(self.accuracy + self.floor_value, 2)

    def copy(self) -> TagPolicyEntry:
        return TagPolicyEntry(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            visible=self.visible,
            accuracy=self.accuracy,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tag_policy_entry(code: str, label: str) -> TagPolicyEntry:
    """Starts a tag policy entry in status draft."""
    return TagPolicyEntry(
        code=code,
        label=label,
        floor_value=0.0,
        visible=False,
        accuracy=0.0,
        attributes={},
        status=TagPolicyEntryStatus.DRAFT,
    )


class TagPolicyEntryStore(Protocol):
    """Keeps tag policy entries by code."""

    def find(self, code: str) -> TagPolicyEntry | None: ...

    def save(self, item: TagPolicyEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyEntry]: ...


@dataclass
class MemoryTagPolicyEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyEntry]
    order: list[str]

    def find(self, code: str) -> TagPolicyEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyEntry) -> None:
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

    def list(self) -> list[TagPolicyEntry]:
        out: list[TagPolicyEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_entry_store() -> TagPolicyEntryStore:
    return MemoryTagPolicyEntryStore(items={}, order=[])


@dataclass
class CachedTagPolicyEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyEntryStore
    entries: dict[str, TagPolicyEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyEntry]:
        return self.inner.list()


def new_cached_tag_policy_entry_store(
    inner: MemoryTagPolicyEntryStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyEntryStore:
    return CachedTagPolicyEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyEntryQuery:
    """Selects tag policy entries. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyEntry]) -> list[TagPolicyEntry]:
        matched: list[TagPolicyEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_entries(store: TagPolicyEntryStore, query: TagPolicyEntryQuery) -> list[TagPolicyEntry]:
    return query.apply(store.list())


class TagPolicyEntryFactor(Protocol):
    """One step of the tag policy entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyEntry, value: float) -> float: ...


@dataclass
class TagPolicyEntryAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: TagPolicyEntry, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class MinimumTagPolicyEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingTagPolicyEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicyEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelTagPolicyEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TagPolicyEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedTagPolicyEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyEntryEngine:
    """Runs the tag policy entry steps in order and keeps a trace of each."""

    steps: list[TagPolicyEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TagPolicyEntry) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[TagPolicyEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tag_policy_entry_engine(flags: Registry) -> TagPolicyEntryEngine:
    return TagPolicyEntryEngine(
        steps=[TagPolicyEntryAccuracyOffsetAdjuster(weight=1.21), MinimumTagPolicyEntryAdjuster(minimum=9.7), RoundingTagPolicyEntryAdjuster(step=0.25), LabelTagPolicyEntryAdjuster(factors={"online": 1.36}), FlaggedTagPolicyEntryAdjuster(flags=flags, flag="tag-policy-entry-default", percent=3.4)],
        trace=[],
        floor=2.8,
        ceiling=76692.9,
    )


@dataclass
class TagPolicyEntryView:
    """How screens and exports show a tag policy entry."""

    code: str
    label_text: str
    floor_value_text: str
    visible: str
    accuracy: str
    status_label: str


def to_tag_policy_entry_view(item: TagPolicyEntry) -> TagPolicyEntryView:
    return TagPolicyEntryView(
        code=item.code,
        label_text=item.label,
        floor_value_text=format(item.floor_value, ".2f"),
        visible=f"{item.visible}",
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_entry_views(items: list[TagPolicyEntry]) -> list[TagPolicyEntryView]:
    views: list[TagPolicyEntryView] = []
    for item in items:
        views.append(to_tag_policy_entry_view(item))
    return views


def sum_tag_policy_entry_view(view: TagPolicyEntryView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_floor_value + parsed_accuracy


@dataclass
class TagPolicyEntryReport:
    """Totals of tag policy entries by label."""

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


def build_tag_policy_entry_report(title: str, items: list[TagPolicyEntry], clock: Clock) -> TagPolicyEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return TagPolicyEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_tag_policy_entry_code(code: str) -> str:
    """Puts a tag policy entry code in its canonical TPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPE-"):
        return clean
    return f"TPE-{clean.replace(' ', '-')}"


def tag_policy_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tiered_steward_slots_for_entry(items: list[TieredStewardSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_tag_policy_entries_from_slot(items: list[TieredStewardSlot]) -> list[TagPolicyEntry]:
    out: list[TagPolicyEntry] = []
    for item in items:
        derived = new_tag_policy_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_tag_policy_entry(item: TagPolicyEntry) -> str:
    return classify_tiered_steward_slot(item.projected_total())


def summarize_certification_batches_for_entry(items: list[CertificationBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_tag_policy_entries_from_batch(items: list[CertificationBatch]) -> list[TagPolicyEntry]:
    out: list[TagPolicyEntry] = []
    for item in items:
        derived = new_tag_policy_entry(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_tag_policy_entry(item: TagPolicyEntry) -> str:
    return certification_batch_bucket(item.projected_total())
