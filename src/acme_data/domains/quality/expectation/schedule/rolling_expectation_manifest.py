"""Rolling expectation manifests: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingExpectationManifestStatus(StrEnum):
    """Where a rolling expectation manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingExpectationManifest:
    """The record of a rolling expectation manifest and its current status."""

    code: str
    name: str
    batch_size: int
    window_days: int
    row_count: int
    model_id: str
    status: RollingExpectationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExpectationManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingExpectationManifestStatus) -> bool:
        match self.status:
            case RollingExpectationManifestStatus.CREATED:
                match next_:
                    case RollingExpectationManifestStatus.PUBLISHED | RollingExpectationManifestStatus.RETIRED:
                        return True
                return False
            case RollingExpectationManifestStatus.VALIDATED:
                match next_:
                    case RollingExpectationManifestStatus.PUBLISHED | RollingExpectationManifestStatus.RETIRED:
                        return True
                return False
            case RollingExpectationManifestStatus.PUBLISHED:
                match next_:
                    case RollingExpectationManifestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingExpectationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling expectation manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling expectation manifest'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.window_days) + float(self.row_count), 2)

    def copy(self) -> RollingExpectationManifest:
        return RollingExpectationManifest(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            window_days=self.window_days,
            row_count=self.row_count,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_expectation_manifest(code: str, name: str) -> RollingExpectationManifest:
    """Starts a rolling expectation manifest in status created."""
    return RollingExpectationManifest(
        code=code,
        name=name,
        batch_size=0,
        window_days=0,
        row_count=0,
        model_id="",
        status=RollingExpectationManifestStatus.CREATED,
    )


class RollingExpectationManifestStore(Protocol):
    """Keeps rolling expectation manifests by code."""

    def find(self, code: str) -> RollingExpectationManifest | None: ...

    def save(self, item: RollingExpectationManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingExpectationManifest]: ...


@dataclass
class MemoryRollingExpectationManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingExpectationManifest]
    order: list[str]

    def find(self, code: str) -> RollingExpectationManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingExpectationManifest) -> None:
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

    def list(self) -> list[RollingExpectationManifest]:
        out: list[RollingExpectationManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_expectation_manifest_store() -> RollingExpectationManifestStore:
    return MemoryRollingExpectationManifestStore(items={}, order=[])


@dataclass
class CachedRollingExpectationManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingExpectationManifestStore
    entries: dict[str, RollingExpectationManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingExpectationManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingExpectationManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingExpectationManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingExpectationManifest]:
        return self.inner.list()


def new_cached_rolling_expectation_manifest_store(
    inner: MemoryRollingExpectationManifestStore,
    ttl: int,
    clock: Clock,
) -> RollingExpectationManifestStore:
    return CachedRollingExpectationManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingExpectationManifestQuery:
    """Selects rolling expectation manifests. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingExpectationManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingExpectationManifest]) -> list[RollingExpectationManifest]:
        matched: list[RollingExpectationManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_expectation_manifests(
    store: RollingExpectationManifestStore,
    query: RollingExpectationManifestQuery,
) -> list[RollingExpectationManifest]:
    return query.apply(store.list())


@dataclass
class RollingExpectationManifestReport:
    """Totals of rolling expectation manifests by name."""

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


def build_rolling_expectation_manifest_report(
    title: str,
    items: list[RollingExpectationManifest],
    clock: Clock,
) -> RollingExpectationManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingExpectationManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_expectation_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33911.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33911.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rolling_expectation_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-expectation-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_rolling_expectation_manifest_code(code: str) -> str:
    """Puts a rolling expectation manifest code in its canonical REM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REM-"):
        return clean
    return f"REM-{clean.replace(' ', '-')}"
