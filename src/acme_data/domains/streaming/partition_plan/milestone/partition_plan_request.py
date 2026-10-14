"""Partition plan requests: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanRequestStatus(StrEnum):
    """Where a partition plan request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PartitionPlanRequest:
    """A partition plan request as the partition plan team keeps it."""

    code: str
    name: str
    visible: bool
    threshold: float
    revision: int
    source: str
    status: PartitionPlanRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanRequestStatus) -> bool:
        match self.status:
            case PartitionPlanRequestStatus.REQUESTED:
                match next_:
                    case PartitionPlanRequestStatus.REVOKED | PartitionPlanRequestStatus.EXPIRED:
                        return True
                return False
            case PartitionPlanRequestStatus.GRANTED:
                return next_ == PartitionPlanRequestStatus.REVOKED or next_ == PartitionPlanRequestStatus.EXPIRED
            case PartitionPlanRequestStatus.REVOKED:
                match next_:
                    case PartitionPlanRequestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_total(self) -> float:
        return round(self.threshold - float(self.revision), 2)

    def copy(self) -> PartitionPlanRequest:
        return PartitionPlanRequest(
            code=self.code,
            name=self.name,
            visible=self.visible,
            threshold=self.threshold,
            revision=self.revision,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_partition_plan_request(code: str, name: str) -> PartitionPlanRequest:
    """Starts a partition plan request in status requested."""
    return PartitionPlanRequest(
        code=code,
        name=name,
        visible=False,
        threshold=0.0,
        revision=0,
        source="",
        status=PartitionPlanRequestStatus.REQUESTED,
    )


class PartitionPlanRequestStore(Protocol):
    """Keeps partition plan requests by code."""

    def find(self, code: str) -> PartitionPlanRequest | None: ...

    def save(self, item: PartitionPlanRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanRequest]: ...


@dataclass
class MemoryPartitionPlanRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanRequest]
    order: list[str]

    def find(self, code: str) -> PartitionPlanRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanRequest) -> None:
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

    def list(self) -> list[PartitionPlanRequest]:
        out: list[PartitionPlanRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_request_store() -> PartitionPlanRequestStore:
    return MemoryPartitionPlanRequestStore(items={}, order=[])


@dataclass
class CachedPartitionPlanRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanRequestStore
    entries: dict[str, PartitionPlanRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanRequest]:
        return self.inner.list()


def new_cached_partition_plan_request_store(
    inner: MemoryPartitionPlanRequestStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanRequestStore:
    return CachedPartitionPlanRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanRequestQuery:
    """Selects partition plan requests. Empty fields match all."""

    source: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanRequest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanRequest]) -> list[PartitionPlanRequest]:
        matched: list[PartitionPlanRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_requests(
    store: PartitionPlanRequestStore,
    query: PartitionPlanRequestQuery,
) -> list[PartitionPlanRequest]:
    return query.apply(store.list())


@dataclass
class PartitionPlanRequestView:
    """How screens and exports show a partition plan request."""

    code: str
    name_text: str
    visible_text: str
    threshold: str
    revision: str
    source: str
    status_label: str


def to_partition_plan_request_view(item: PartitionPlanRequest) -> PartitionPlanRequestView:
    return PartitionPlanRequestView(
        code=truncate(item.code, 40),
        name_text=item.name,
        visible_text=f"{item.visible}",
        threshold=format(item.threshold, ".2f"),
        revision=str(item.revision),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_request_views(items: list[PartitionPlanRequest]) -> list[PartitionPlanRequestView]:
    views: list[PartitionPlanRequestView] = []
    for item in items:
        views.append(to_partition_plan_request_view(item))
    return views


def sum_partition_plan_request_view(view: PartitionPlanRequestView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_revision = int(view.revision)
    return parsed_threshold + float(parsed_revision)


@dataclass
class PartitionPlanRequestReport:
    """Totals of partition plan requests by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_partition_plan_request_report(
    title: str,
    items: list[PartitionPlanRequest],
    clock: Clock,
) -> PartitionPlanRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return PartitionPlanRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_partition_plan_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def partition_plan_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def partition_plan_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20239.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20239.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_partition_plan_request_code(code: str) -> str:
    """Puts a partition plan request code in its canonical PPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPR-"):
        return clean
    return f"PPR-{clean.replace(' ', '-')}"
