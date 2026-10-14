"""Batched replay exceptions: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.manifests.default_replay_profile import DefaultReplayProfile
from acme_data.domains.streaming.replay.manifests.seasonal_replay_manifest import classify_seasonal_replay_manifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedReplayExceptionStatus(StrEnum):
    """Where a batched replay exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedReplayException:
    """A batched replay exception. Its code is unique within a tenant."""

    code: str
    name: str
    source: str
    owner_id: str
    starts_at: int
    external_ref: str
    version: int
    region: str
    status: BatchedReplayExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedReplayExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedReplayExceptionStatus) -> bool:
        match self.status:
            case BatchedReplayExceptionStatus.PLANNED:
                match next_:
                    case BatchedReplayExceptionStatus.IN_PROGRESS:
                        return True
                return False
            case BatchedReplayExceptionStatus.SCHEDULED:
                return next_ == BatchedReplayExceptionStatus.IN_PROGRESS or next_ == BatchedReplayExceptionStatus.COMPLETED
            case BatchedReplayExceptionStatus.IN_PROGRESS:
                match next_:
                    case BatchedReplayExceptionStatus.COMPLETED | BatchedReplayExceptionStatus.CANCELLED:
                        return True
                return False
            case BatchedReplayExceptionStatus.COMPLETED:
                match next_:
                    case BatchedReplayExceptionStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedReplayExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched replay exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(float(self.version) * float(self.starts_at), 2)

    def copy(self) -> BatchedReplayException:
        return BatchedReplayException(
            code=self.code,
            name=self.name,
            source=self.source,
            owner_id=self.owner_id,
            starts_at=self.starts_at,
            external_ref=self.external_ref,
            version=self.version,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_replay_exception(code: str, name: str) -> BatchedReplayException:
    """Starts a batched replay exception in status planned."""
    return BatchedReplayException(
        code=code,
        name=name,
        source="",
        owner_id="",
        starts_at=0,
        external_ref="",
        version=0,
        region="",
        status=BatchedReplayExceptionStatus.PLANNED,
    )


class BatchedReplayExceptionStore(Protocol):
    """Keeps batched replay exceptions by code."""

    def find(self, code: str) -> BatchedReplayException | None: ...

    def save(self, item: BatchedReplayException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedReplayException]: ...


@dataclass
class MemoryBatchedReplayExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedReplayException]
    order: list[str]

    def find(self, code: str) -> BatchedReplayException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedReplayException) -> None:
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

    def list(self) -> list[BatchedReplayException]:
        out: list[BatchedReplayException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_replay_exception_store() -> BatchedReplayExceptionStore:
    return MemoryBatchedReplayExceptionStore(items={}, order=[])


@dataclass
class CachedBatchedReplayExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedReplayExceptionStore
    entries: dict[str, BatchedReplayException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedReplayException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedReplayException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedReplayException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedReplayException]:
        return self.inner.list()


def new_cached_batched_replay_exception_store(
    inner: MemoryBatchedReplayExceptionStore,
    ttl: int,
    clock: Clock,
) -> BatchedReplayExceptionStore:
    return CachedBatchedReplayExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedReplayExceptionQuery:
    """Selects batched replay exceptions. Empty fields match all."""

    source: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedReplayException) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedReplayException]) -> list[BatchedReplayException]:
        matched: list[BatchedReplayException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_replay_exceptions(
    store: BatchedReplayExceptionStore,
    query: BatchedReplayExceptionQuery,
) -> list[BatchedReplayException]:
    return query.apply(store.list())


class BatchedReplayExceptionFactor(Protocol):
    """One step of the batched replay exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedReplayException, value: float) -> float: ...


@dataclass
class MinimumBatchedReplayExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedReplayException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedReplayExceptionVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: BatchedReplayException, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class FlaggedBatchedReplayExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedReplayException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedReplayExceptionEngine:
    """Runs the batched replay exception steps in order and keeps a trace of each."""

    steps: list[BatchedReplayExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedReplayException) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[BatchedReplayException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_replay_exception_engine(flags: Registry) -> BatchedReplayExceptionEngine:
    return BatchedReplayExceptionEngine(
        steps=[MinimumBatchedReplayExceptionAdjuster(minimum=46.2), BatchedReplayExceptionVersionOffsetAdjuster(weight=1.54), FlaggedBatchedReplayExceptionAdjuster(flags=flags, flag="batched-replay-exception-global", percent=3.1)],
        trace=[],
        floor=3.9,
        ceiling=15855.1,
    )


@dataclass
class BatchedReplayExceptionView:
    """How screens and exports show a batched replay exception."""

    code: str
    name: str
    source: str
    owner_id: str
    starts_at_text: str
    external_ref: str
    version_text: str
    region: str
    status_label: str


def to_batched_replay_exception_view(item: BatchedReplayException) -> BatchedReplayExceptionView:
    return BatchedReplayExceptionView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 64),
        source=item.source,
        owner_id=item.owner_id,
        starts_at_text=str(item.starts_at),
        external_ref=item.external_ref,
        version_text=str(item.version),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_batched_replay_exception_views(items: list[BatchedReplayException]) -> list[BatchedReplayExceptionView]:
    views: list[BatchedReplayExceptionView] = []
    for item in items:
        views.append(to_batched_replay_exception_view(item))
    return views


def sum_batched_replay_exception_view(view: BatchedReplayExceptionView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_version = int(view.version_text)
    return float(parsed_starts_at) + float(parsed_version)


@dataclass
class BatchedReplayExceptionReport:
    """Totals of batched replay exceptions by source."""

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


def build_batched_replay_exception_report(
    title: str,
    items: list[BatchedReplayException],
    clock: Clock,
) -> BatchedReplayExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return BatchedReplayExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_replay_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_replay_exception_code(code: str) -> str:
    """Puts a batched replay exception code in its canonical BRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BRE-"):
        return clean
    return f"BRE-{clean.replace(' ', '-')}"


def probe_batched_replay_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-replay-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_replay_profiles_for_exception(items: list[DefaultReplayProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_batched_replay_exceptions_from_profile(
    items: list[DefaultReplayProfile],
) -> list[BatchedReplayException]:
    out: list[BatchedReplayException] = []
    for item in items:
        derived = new_batched_replay_exception(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_batched_replay_exception(item: BatchedReplayException) -> str:
    return classify_seasonal_replay_manifest(item.net_volume())
