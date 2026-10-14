"""Default mapping slots: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultMappingSlotStatus(StrEnum):
    """Where a default mapping slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultMappingSlot:
    """A default mapping slot. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    owner_id: str
    retries: int
    approved: bool
    status: DefaultMappingSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMappingSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultMappingSlotStatus) -> bool:
        match self.status:
            case DefaultMappingSlotStatus.REQUESTED:
                match next_:
                    case DefaultMappingSlotStatus.GRANTED:
                        return True
                return False
            case DefaultMappingSlotStatus.GRANTED:
                return next_ == DefaultMappingSlotStatus.REVOKED or next_ == DefaultMappingSlotStatus.EXPIRED
            case DefaultMappingSlotStatus.REVOKED:
                return next_ == DefaultMappingSlotStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultMappingSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default mapping slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> DefaultMappingSlot:
        return DefaultMappingSlot(
            code=self.code,
            title=self.title,
            summary=self.summary,
            owner_id=self.owner_id,
            retries=self.retries,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_mapping_slot(code: str, title: str) -> DefaultMappingSlot:
    """Starts a default mapping slot in status requested."""
    return DefaultMappingSlot(
        code=code,
        title=title,
        summary="",
        owner_id="",
        retries=0,
        approved=False,
        status=DefaultMappingSlotStatus.REQUESTED,
    )


class DefaultMappingSlotStore(Protocol):
    """Keeps default mapping slots by code."""

    def find(self, code: str) -> DefaultMappingSlot | None: ...

    def save(self, item: DefaultMappingSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMappingSlot]: ...


@dataclass
class MemoryDefaultMappingSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMappingSlot]
    order: list[str]

    def find(self, code: str) -> DefaultMappingSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMappingSlot) -> None:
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

    def list(self) -> list[DefaultMappingSlot]:
        out: list[DefaultMappingSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_mapping_slot_store() -> DefaultMappingSlotStore:
    return MemoryDefaultMappingSlotStore(items={}, order=[])


@dataclass
class CachedDefaultMappingSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMappingSlotStore
    entries: dict[str, DefaultMappingSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMappingSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMappingSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMappingSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMappingSlot]:
        return self.inner.list()


def new_cached_default_mapping_slot_store(
    inner: MemoryDefaultMappingSlotStore,
    ttl: int,
    clock: Clock,
) -> DefaultMappingSlotStore:
    return CachedDefaultMappingSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultMappingSlotQuery:
    """Selects default mapping slots. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMappingSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMappingSlot]) -> list[DefaultMappingSlot]:
        matched: list[DefaultMappingSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_mapping_slots(
    store: DefaultMappingSlotStore,
    query: DefaultMappingSlotQuery,
) -> list[DefaultMappingSlot]:
    return query.apply(store.list())


@dataclass
class DefaultMappingSlotView:
    """How screens and exports show a default mapping slot."""

    code_text: str
    title_text: str
    summary: str
    owner_id: str
    retries: str
    approved_text: str
    status_label: str


def to_default_mapping_slot_view(item: DefaultMappingSlot) -> DefaultMappingSlotView:
    return DefaultMappingSlotView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        summary=item.summary,
        owner_id=item.owner_id,
        retries=str(item.retries),
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_default_mapping_slot_views(items: list[DefaultMappingSlot]) -> list[DefaultMappingSlotView]:
    views: list[DefaultMappingSlotView] = []
    for item in items:
        views.append(to_default_mapping_slot_view(item))
    return views


def sum_default_mapping_slot_view(view: DefaultMappingSlotView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class DefaultMappingSlotReport:
    """Totals of default mapping slots by title."""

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


def build_default_mapping_slot_report(
    title: str,
    items: list[DefaultMappingSlot],
    clock: Clock,
) -> DefaultMappingSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultMappingSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_mapping_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def default_mapping_slot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_default_mapping_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-mapping-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_mapping_slot_code(code: str) -> str:
    """Puts a default mapping slot code in its canonical DMS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DMS-"):
        return clean
    return f"DMS-{clean.replace(' ', '-')}"
