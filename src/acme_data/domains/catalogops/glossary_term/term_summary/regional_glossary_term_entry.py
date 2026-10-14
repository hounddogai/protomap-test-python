"""Regional glossary term entries: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.profile.manual_tag_policy_adjustment import (
    classify_manual_tag_policy_adjustment,
)
from acme_data.domains.catalogops.tag_policy.profile.tag_policy_item import TagPolicyItem
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalGlossaryTermEntryStatus(StrEnum):
    """Where a regional glossary term entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalGlossaryTermEntry:
    """One regional glossary term entry, with what the planners need to act on it."""

    code: str
    title: str
    attributes: dict[str, str]
    column: str
    partition: str
    bytes_scanned: int
    checksum: str
    limit: int
    status: RegionalGlossaryTermEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGlossaryTermEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalGlossaryTermEntryStatus) -> bool:
        match self.status:
            case RegionalGlossaryTermEntryStatus.DRAFT:
                return next_ == RegionalGlossaryTermEntryStatus.ACTIVE
            case RegionalGlossaryTermEntryStatus.PENDING:
                match next_:
                    case RegionalGlossaryTermEntryStatus.SUSPENDED:
                        return True
                return False
            case RegionalGlossaryTermEntryStatus.ACTIVE:
                match next_:
                    case RegionalGlossaryTermEntryStatus.SUSPENDED | RegionalGlossaryTermEntryStatus.CLOSED:
                        return True
                return False
            case RegionalGlossaryTermEntryStatus.SUSPENDED:
                return next_ == RegionalGlossaryTermEntryStatus.CLOSED
        return False

    def move_to(self, next_: RegionalGlossaryTermEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional glossary term entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.limit) * float(self.bytes_scanned), 2)

    def copy(self) -> RegionalGlossaryTermEntry:
        return RegionalGlossaryTermEntry(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            column=self.column,
            partition=self.partition,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_glossary_term_entry(code: str, title: str) -> RegionalGlossaryTermEntry:
    """Starts a regional glossary term entry in status draft."""
    return RegionalGlossaryTermEntry(
        code=code,
        title=title,
        attributes={},
        column="",
        partition="",
        bytes_scanned=0,
        checksum="",
        limit=0,
        status=RegionalGlossaryTermEntryStatus.DRAFT,
    )


class RegionalGlossaryTermEntryRule(Protocol):
    """A rule a regional glossary term entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalGlossaryTermEntry) -> list[str]: ...


@dataclass
class RegionalGlossaryTermEntryRequiredTitleRule:
    message: str

    def check(self, item: RegionalGlossaryTermEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGlossaryTermEntryBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RegionalGlossaryTermEntry) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalGlossaryTermEntryRequiredCodeRule:
    message: str

    def check(self, item: RegionalGlossaryTermEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGlossaryTermEntryValidator:
    """Runs every rule of a regional glossary term entry."""

    rules: list[RegionalGlossaryTermEntryRule]

    def validate(self, item: RegionalGlossaryTermEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalGlossaryTermEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalGlossaryTermEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_glossary_term_entry_validator() -> RegionalGlossaryTermEntryValidator:
    return RegionalGlossaryTermEntryValidator(
        rules=[RegionalGlossaryTermEntryRequiredTitleRule(message="regional glossary term entry needs this field"), RegionalGlossaryTermEntryBytesScannedRangeRule(min=16, max=255), RegionalGlossaryTermEntryRequiredCodeRule(message="regional glossary term entry needs an entry")],
    )


class RegionalGlossaryTermEntryStore(Protocol):
    """Keeps regional glossary term entries by code."""

    def find(self, code: str) -> RegionalGlossaryTermEntry | None: ...

    def save(self, item: RegionalGlossaryTermEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalGlossaryTermEntry]: ...


@dataclass
class MemoryRegionalGlossaryTermEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalGlossaryTermEntry]
    order: list[str]

    def find(self, code: str) -> RegionalGlossaryTermEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalGlossaryTermEntry) -> None:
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

    def list(self) -> list[RegionalGlossaryTermEntry]:
        out: list[RegionalGlossaryTermEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_glossary_term_entry_store() -> RegionalGlossaryTermEntryStore:
    return MemoryRegionalGlossaryTermEntryStore(items={}, order=[])


@dataclass
class CachedRegionalGlossaryTermEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalGlossaryTermEntryStore
    entries: dict[str, RegionalGlossaryTermEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalGlossaryTermEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalGlossaryTermEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalGlossaryTermEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalGlossaryTermEntry]:
        return self.inner.list()


def new_cached_regional_glossary_term_entry_store(
    inner: MemoryRegionalGlossaryTermEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalGlossaryTermEntryStore:
    return CachedRegionalGlossaryTermEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalGlossaryTermEntryQuery:
    """Selects regional glossary term entries. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalGlossaryTermEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalGlossaryTermEntry]) -> list[RegionalGlossaryTermEntry]:
        matched: list[RegionalGlossaryTermEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_glossary_term_entries(
    store: RegionalGlossaryTermEntryStore,
    query: RegionalGlossaryTermEntryQuery,
) -> list[RegionalGlossaryTermEntry]:
    return query.apply(store.list())


class RegionalGlossaryTermEntryModifier(Protocol):
    """One step of the regional glossary term entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalGlossaryTermEntry, value: float) -> float: ...


@dataclass
class RegionalGlossaryTermEntryLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: RegionalGlossaryTermEntry, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TieredRegionalGlossaryTermEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalGlossaryTermEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRegionalGlossaryTermEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalGlossaryTermEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalGlossaryTermEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalGlossaryTermEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalGlossaryTermEntryEngine:
    """Runs the regional glossary term entry steps in order and keeps a trace of each."""

    steps: list[RegionalGlossaryTermEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalGlossaryTermEntry) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalGlossaryTermEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_glossary_term_entry_engine() -> RegionalGlossaryTermEntryEngine:
    return RegionalGlossaryTermEntryEngine(
        steps=[RegionalGlossaryTermEntryLimitOffsetAdjuster(weight=1.74), TieredRegionalGlossaryTermEntryAdjuster(bounds=[4844.0, 8179.0], rates=[0.91, 0.82]), PercentRegionalGlossaryTermEntryAdjuster(percent=-24.6), MinimumRegionalGlossaryTermEntryAdjuster(minimum=47.8)],
        trace=[],
        floor=0.4,
        ceiling=71487.6,
    )


@dataclass
class RegionalGlossaryTermEntryView:
    """How screens and exports show a regional glossary term entry."""

    code_text: str
    title: str
    column: str
    partition: str
    bytes_scanned_text: str
    checksum: str
    limit: str
    status_label: str


def to_regional_glossary_term_entry_view(item: RegionalGlossaryTermEntry) -> RegionalGlossaryTermEntryView:
    return RegionalGlossaryTermEntryView(
        code_text=item.code,
        title=item.title,
        column=item.column,
        partition=item.partition,
        bytes_scanned_text=str(item.bytes_scanned),
        checksum=item.checksum,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_regional_glossary_term_entry_views(
    items: list[RegionalGlossaryTermEntry],
) -> list[RegionalGlossaryTermEntryView]:
    views: list[RegionalGlossaryTermEntryView] = []
    for item in items:
        views.append(to_regional_glossary_term_entry_view(item))
    return views


def sum_regional_glossary_term_entry_view(view: RegionalGlossaryTermEntryView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_limit = int(view.limit)
    return float(parsed_bytes_scanned) + float(parsed_limit)


@dataclass
class RegionalGlossaryTermEntryReport:
    """Totals of regional glossary term entries by title."""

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


def build_regional_glossary_term_entry_report(
    title: str,
    items: list[RegionalGlossaryTermEntry],
    clock: Clock,
) -> RegionalGlossaryTermEntryReport:
    groups: dict[str, list[RegionalGlossaryTermEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalGlossaryTermEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return RegionalGlossaryTermEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_glossary_term_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_regional_glossary_term_entry_code(code: str) -> str:
    """Puts a regional glossary term entry code in its canonical RGTE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RGTE-"):
        return clean
    return f"RGTE-{clean.replace(' ', '-')}"


def summarize_tag_policy_items_for_entry(items: list[TagPolicyItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_regional_glossary_term_entries_from_item(items: list[TagPolicyItem]) -> list[RegionalGlossaryTermEntry]:
    out: list[RegionalGlossaryTermEntry] = []
    for item in items:
        derived = new_regional_glossary_term_entry(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def rank_regional_glossary_term_entry(item: RegionalGlossaryTermEntry) -> str:
    return classify_manual_tag_policy_adjustment(item.adjusted_total())
