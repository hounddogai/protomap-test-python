"""Regional connector entries: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.throttle_adjustment.legacy_throttle_adjustment import (
    LegacyThrottleAdjustment,
    legacy_throttle_adjustment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalConnectorEntryStatus(StrEnum):
    """Where a regional connector entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalConnectorEntry:
    """A regional connector entry as the connector team keeps it."""

    code: str
    name: str
    threshold: float
    score: float
    active: bool
    status: RegionalConnectorEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConnectorEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalConnectorEntryStatus) -> bool:
        match self.status:
            case RegionalConnectorEntryStatus.OPEN:
                match next_:
                    case RegionalConnectorEntryStatus.RESOLVED:
                        return True
                return False
            case RegionalConnectorEntryStatus.IN_REVIEW:
                match next_:
                    case RegionalConnectorEntryStatus.RESOLVED | RegionalConnectorEntryStatus.REOPENED:
                        return True
                return False
            case RegionalConnectorEntryStatus.RESOLVED:
                return next_ == RegionalConnectorEntryStatus.REOPENED
            case RegionalConnectorEntryStatus.REOPENED:
                return next_ == RegionalConnectorEntryStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalConnectorEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional connector entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_load(self) -> float:
        return round(self.score * self.threshold, 2)

    def copy(self) -> RegionalConnectorEntry:
        return RegionalConnectorEntry(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            score=self.score,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_connector_entry(code: str, name: str) -> RegionalConnectorEntry:
    """Starts a regional connector entry in status open."""
    return RegionalConnectorEntry(
        code=code,
        name=name,
        threshold=0.0,
        score=0.0,
        active=False,
        status=RegionalConnectorEntryStatus.OPEN,
    )


class RegionalConnectorEntryRule(Protocol):
    """A rule a regional connector entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConnectorEntry) -> list[str]: ...


@dataclass
class RegionalConnectorEntryThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RegionalConnectorEntry) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalConnectorEntryRequiredCodeRule:
    message: str

    def check(self, item: RegionalConnectorEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConnectorEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalConnectorEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class RegionalConnectorEntryCodeLengthRule:
    max_length: int

    def check(self, item: RegionalConnectorEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConnectorEntryValidator:
    """Runs every rule of a regional connector entry."""

    rules: list[RegionalConnectorEntryRule]

    def validate(self, item: RegionalConnectorEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalConnectorEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConnectorEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_connector_entry_validator() -> RegionalConnectorEntryValidator:
    return RegionalConnectorEntryValidator(
        rules=[RegionalConnectorEntryThresholdRangeRule(min=7.0, max=1637.8), RegionalConnectorEntryRequiredCodeRule(message="regional connector entry needs an entry"), RegionalConnectorEntryAllowedCodeRule(allowed=["tiered"]), RegionalConnectorEntryCodeLengthRule(max_length=3600)],
    )


class RegionalConnectorEntryStore(Protocol):
    """Keeps regional connector entries by code."""

    def find(self, code: str) -> RegionalConnectorEntry | None: ...

    def save(self, item: RegionalConnectorEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConnectorEntry]: ...


@dataclass
class MemoryRegionalConnectorEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConnectorEntry]
    order: list[str]

    def find(self, code: str) -> RegionalConnectorEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConnectorEntry) -> None:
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

    def list(self) -> list[RegionalConnectorEntry]:
        out: list[RegionalConnectorEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_connector_entry_store() -> RegionalConnectorEntryStore:
    return MemoryRegionalConnectorEntryStore(items={}, order=[])


@dataclass
class CachedRegionalConnectorEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConnectorEntryStore
    entries: dict[str, RegionalConnectorEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConnectorEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConnectorEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConnectorEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConnectorEntry]:
        return self.inner.list()


def new_cached_regional_connector_entry_store(
    inner: MemoryRegionalConnectorEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalConnectorEntryStore:
    return CachedRegionalConnectorEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConnectorEntryQuery:
    """Selects regional connector entries. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConnectorEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConnectorEntry]) -> list[RegionalConnectorEntry]:
        matched: list[RegionalConnectorEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_connector_entries(
    store: RegionalConnectorEntryStore,
    query: RegionalConnectorEntryQuery,
) -> list[RegionalConnectorEntry]:
    return query.apply(store.list())


@dataclass
class RegionalConnectorEntryView:
    """How screens and exports show a regional connector entry."""

    code_text: str
    name_text: str
    threshold: str
    score: str
    active: str
    status_label: str


def to_regional_connector_entry_view(item: RegionalConnectorEntry) -> RegionalConnectorEntryView:
    return RegionalConnectorEntryView(
        code_text=item.code,
        name_text=truncate(item.name, 64),
        threshold=format(item.threshold, ".2f"),
        score=format(item.score, ".2f"),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_connector_entry_views(items: list[RegionalConnectorEntry]) -> list[RegionalConnectorEntryView]:
    views: list[RegionalConnectorEntryView] = []
    for item in items:
        views.append(to_regional_connector_entry_view(item))
    return views


def sum_regional_connector_entry_view(view: RegionalConnectorEntryView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_score = float(view.score)
    return parsed_threshold + parsed_score


@dataclass
class RegionalConnectorEntryReport:
    """Totals of regional connector entries by name."""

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


def build_regional_connector_entry_report(
    title: str,
    items: list[RegionalConnectorEntry],
    clock: Clock,
) -> RegionalConnectorEntryReport:
    groups: dict[str, list[RegionalConnectorEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalConnectorEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return RegionalConnectorEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalConnectorEntryCoordinator:
    """Moves regional connector entries through their life cycle and keeps a journal of what it did."""

    store: RegionalConnectorEntryStore
    validator: RegionalConnectorEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional connector entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalConnectorEntryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional connector entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalConnectorEntryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_regional_connector_entry_coordinator(
    store: RegionalConnectorEntryStore,
    clock: Clock,
) -> RegionalConnectorEntryCoordinator:
    return RegionalConnectorEntryCoordinator(
        store=store,
        validator=default_regional_connector_entry_validator(),
        clock=clock,
        journal=[],
    )


def regional_connector_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_regional_connector_entry_code(code: str) -> str:
    """Puts a regional connector entry code in its canonical RCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCE-"):
        return clean
    return f"RCE-{clean.replace(' ', '-')}"


def summarize_legacy_throttle_adjustments_for_entry(items: list[LegacyThrottleAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_regional_connector_entries_from_adjustment(
    items: list[LegacyThrottleAdjustment],
) -> list[RegionalConnectorEntry]:
    out: list[RegionalConnectorEntry] = []
    for item in items:
        derived = new_regional_connector_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_regional_connector_entry(item: RegionalConnectorEntry) -> float:
    return legacy_throttle_adjustment_weight(8, True)
