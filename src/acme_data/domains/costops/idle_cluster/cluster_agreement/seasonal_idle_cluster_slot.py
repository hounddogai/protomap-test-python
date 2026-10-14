"""Seasonal idle cluster slots: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalIdleClusterSlotStatus(StrEnum):
    """Where a seasonal idle cluster slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalIdleClusterSlot:
    """One seasonal idle cluster slot, with what the planners need to act on it."""

    code: str
    label: str
    tags: list[str]
    segment: str
    minimum: float
    checksum: str
    version: int
    summary: str
    retries: int
    status: SeasonalIdleClusterSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalIdleClusterSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalIdleClusterSlotStatus) -> bool:
        match self.status:
            case SeasonalIdleClusterSlotStatus.PLANNED:
                return next_ == SeasonalIdleClusterSlotStatus.COMPLETED
            case SeasonalIdleClusterSlotStatus.SCHEDULED:
                match next_:
                    case SeasonalIdleClusterSlotStatus.IN_PROGRESS | SeasonalIdleClusterSlotStatus.CANCELLED:
                        return True
                return False
            case SeasonalIdleClusterSlotStatus.IN_PROGRESS:
                match next_:
                    case SeasonalIdleClusterSlotStatus.COMPLETED | SeasonalIdleClusterSlotStatus.CANCELLED:
                        return True
                return False
            case SeasonalIdleClusterSlotStatus.COMPLETED:
                return next_ == SeasonalIdleClusterSlotStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalIdleClusterSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal idle cluster slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(float(self.version) - self.minimum, 2)

    def copy(self) -> SeasonalIdleClusterSlot:
        return SeasonalIdleClusterSlot(
            code=self.code,
            label=self.label,
            tags=self.tags,
            segment=self.segment,
            minimum=self.minimum,
            checksum=self.checksum,
            version=self.version,
            summary=self.summary,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_idle_cluster_slot(code: str, label: str) -> SeasonalIdleClusterSlot:
    """Starts a seasonal idle cluster slot in status planned."""
    return SeasonalIdleClusterSlot(
        code=code,
        label=label,
        tags=[],
        segment="",
        minimum=0.0,
        checksum="",
        version=0,
        summary="",
        retries=0,
        status=SeasonalIdleClusterSlotStatus.PLANNED,
    )


class SeasonalIdleClusterSlotRule(Protocol):
    """A rule a seasonal idle cluster slot must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalIdleClusterSlot) -> list[str]: ...


@dataclass
class SeasonalIdleClusterSlotRequiredCodeRule:
    message: str

    def check(self, item: SeasonalIdleClusterSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalIdleClusterSlotChecksumLengthRule:
    max_length: int

    def check(self, item: SeasonalIdleClusterSlot) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalIdleClusterSlotRequiredChecksumRule:
    message: str

    def check(self, item: SeasonalIdleClusterSlot) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalIdleClusterSlotAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: SeasonalIdleClusterSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is expired"]
        return []


@dataclass
class SeasonalIdleClusterSlotLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalIdleClusterSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalIdleClusterSlotValidator:
    """Runs every rule of a seasonal idle cluster slot."""

    rules: list[SeasonalIdleClusterSlotRule]

    def validate(self, item: SeasonalIdleClusterSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalIdleClusterSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalIdleClusterSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_idle_cluster_slot_validator() -> SeasonalIdleClusterSlotValidator:
    return SeasonalIdleClusterSlotValidator(
        rules=[SeasonalIdleClusterSlotRequiredCodeRule(message="seasonal idle cluster slot needs this field"), SeasonalIdleClusterSlotChecksumLengthRule(max_length=16), SeasonalIdleClusterSlotRequiredChecksumRule(message="seasonal idle cluster slot needs this field"), SeasonalIdleClusterSlotAllowedSegmentRule(allowed=["manual"]), SeasonalIdleClusterSlotLabelLengthRule(max_length=1000)],
    )


class SeasonalIdleClusterSlotStore(Protocol):
    """Keeps seasonal idle cluster slots by code."""

    def find(self, code: str) -> SeasonalIdleClusterSlot | None: ...

    def save(self, item: SeasonalIdleClusterSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalIdleClusterSlot]: ...


@dataclass
class MemorySeasonalIdleClusterSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalIdleClusterSlot]
    order: list[str]

    def find(self, code: str) -> SeasonalIdleClusterSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalIdleClusterSlot) -> None:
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

    def list(self) -> list[SeasonalIdleClusterSlot]:
        out: list[SeasonalIdleClusterSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_idle_cluster_slot_store() -> SeasonalIdleClusterSlotStore:
    return MemorySeasonalIdleClusterSlotStore(items={}, order=[])


@dataclass
class CachedSeasonalIdleClusterSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalIdleClusterSlotStore
    entries: dict[str, SeasonalIdleClusterSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalIdleClusterSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalIdleClusterSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalIdleClusterSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalIdleClusterSlot]:
        return self.inner.list()


def new_cached_seasonal_idle_cluster_slot_store(
    inner: MemorySeasonalIdleClusterSlotStore,
    ttl: int,
    clock: Clock,
) -> SeasonalIdleClusterSlotStore:
    return CachedSeasonalIdleClusterSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalIdleClusterSlotQuery:
    """Selects seasonal idle cluster slots. Empty fields match all."""

    segment: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalIdleClusterSlot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalIdleClusterSlot]) -> list[SeasonalIdleClusterSlot]:
        matched: list[SeasonalIdleClusterSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_idle_cluster_slots(
    store: SeasonalIdleClusterSlotStore,
    query: SeasonalIdleClusterSlotQuery,
) -> list[SeasonalIdleClusterSlot]:
    return query.apply(store.list())


@dataclass
class SeasonalIdleClusterSlotView:
    """How screens and exports show a seasonal idle cluster slot."""

    code_text: str
    label: str
    segment_text: str
    minimum: str
    checksum: str
    version_text: str
    summary: str
    retries: str
    status_label: str


def to_seasonal_idle_cluster_slot_view(item: SeasonalIdleClusterSlot) -> SeasonalIdleClusterSlotView:
    return SeasonalIdleClusterSlotView(
        code_text=item.code,
        label=item.label,
        segment_text=item.segment,
        minimum=format(item.minimum, ".2f"),
        checksum=item.checksum,
        version_text=str(item.version),
        summary=item.summary,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_idle_cluster_slot_views(items: list[SeasonalIdleClusterSlot]) -> list[SeasonalIdleClusterSlotView]:
    views: list[SeasonalIdleClusterSlotView] = []
    for item in items:
        views.append(to_seasonal_idle_cluster_slot_view(item))
    return views


def sum_seasonal_idle_cluster_slot_view(view: SeasonalIdleClusterSlotView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_version = int(view.version_text)
    parsed_retries = int(view.retries)
    return parsed_minimum + float(parsed_version) + float(parsed_retries)


@dataclass
class SeasonalIdleClusterSlotReport:
    """Totals of seasonal idle cluster slots by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_seasonal_idle_cluster_slot_report(
    title: str,
    items: list[SeasonalIdleClusterSlot],
    clock: Clock,
) -> SeasonalIdleClusterSlotReport:
    groups: dict[str, list[SeasonalIdleClusterSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalIdleClusterSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return SeasonalIdleClusterSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_idle_cluster_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_seasonal_idle_cluster_slot_code(code: str) -> str:
    """Puts a seasonal idle cluster slot code in its canonical SICS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SICS-"):
        return clean
    return f"SICS-{clean.replace(' ', '-')}"
