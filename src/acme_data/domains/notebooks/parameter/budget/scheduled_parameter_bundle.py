"""Scheduled parameter bundles: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledParameterBundleStatus(StrEnum):
    """Where a scheduled parameter bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledParameterBundle:
    """A scheduled parameter bundle as the parameter team keeps it."""

    code: str
    label: str
    bytes_scanned: int
    watermark: int
    drift: float
    sequence: int
    visible: bool
    null_ratio: float
    score: float
    job_id: str
    status: ScheduledParameterBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledParameterBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledParameterBundleStatus) -> bool:
        match self.status:
            case ScheduledParameterBundleStatus.PROPOSED:
                match next_:
                    case ScheduledParameterBundleStatus.APPROVED | ScheduledParameterBundleStatus.REJECTED:
                        return True
                return False
            case ScheduledParameterBundleStatus.APPROVED:
                return next_ == ScheduledParameterBundleStatus.REJECTED or next_ == ScheduledParameterBundleStatus.WITHDRAWN
            case ScheduledParameterBundleStatus.REJECTED:
                return next_ == ScheduledParameterBundleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledParameterBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled parameter bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(self.null_ratio * float(self.sequence), 2)

    def copy(self) -> ScheduledParameterBundle:
        return ScheduledParameterBundle(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            watermark=self.watermark,
            drift=self.drift,
            sequence=self.sequence,
            visible=self.visible,
            null_ratio=self.null_ratio,
            score=self.score,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_parameter_bundle(code: str, label: str) -> ScheduledParameterBundle:
    """Starts a scheduled parameter bundle in status proposed."""
    return ScheduledParameterBundle(
        code=code,
        label=label,
        bytes_scanned=0,
        watermark=0,
        drift=0.0,
        sequence=0,
        visible=False,
        null_ratio=0.0,
        score=0.0,
        job_id="",
        status=ScheduledParameterBundleStatus.PROPOSED,
    )


class ScheduledParameterBundleStore(Protocol):
    """Keeps scheduled parameter bundles by code."""

    def find(self, code: str) -> ScheduledParameterBundle | None: ...

    def save(self, item: ScheduledParameterBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledParameterBundle]: ...


@dataclass
class MemoryScheduledParameterBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledParameterBundle]
    order: list[str]

    def find(self, code: str) -> ScheduledParameterBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledParameterBundle) -> None:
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

    def list(self) -> list[ScheduledParameterBundle]:
        out: list[ScheduledParameterBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_parameter_bundle_store() -> ScheduledParameterBundleStore:
    return MemoryScheduledParameterBundleStore(items={}, order=[])


@dataclass
class CachedScheduledParameterBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledParameterBundleStore
    entries: dict[str, ScheduledParameterBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledParameterBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledParameterBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledParameterBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledParameterBundle]:
        return self.inner.list()


def new_cached_scheduled_parameter_bundle_store(
    inner: MemoryScheduledParameterBundleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledParameterBundleStore:
    return CachedScheduledParameterBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledParameterBundleQuery:
    """Selects scheduled parameter bundles. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledParameterBundle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledParameterBundle]) -> list[ScheduledParameterBundle]:
        matched: list[ScheduledParameterBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_parameter_bundles(
    store: ScheduledParameterBundleStore,
    query: ScheduledParameterBundleQuery,
) -> list[ScheduledParameterBundle]:
    return query.apply(store.list())


@dataclass
class ScheduledParameterBundleReport:
    """Totals of scheduled parameter bundles by label."""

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


def build_scheduled_parameter_bundle_report(
    title: str,
    items: list[ScheduledParameterBundle],
    clock: Clock,
) -> ScheduledParameterBundleReport:
    groups: dict[str, list[ScheduledParameterBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledParameterBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return ScheduledParameterBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_parameter_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_parameter_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_parameter_bundle_code(code: str) -> str:
    """Puts a scheduled parameter bundle code in its canonical SPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPB-"):
        return clean
    return f"SPB-{clean.replace(' ', '-')}"


def probe_scheduled_parameter_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-parameter-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
