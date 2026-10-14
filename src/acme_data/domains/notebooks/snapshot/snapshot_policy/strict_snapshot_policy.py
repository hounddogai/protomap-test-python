"""Strict snapshot policies: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictSnapshotPolicyStatus(StrEnum):
    """Where a strict snapshot policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictSnapshotPolicy:
    """A strict snapshot policy. Its code is unique within a tenant."""

    code: str
    name: str
    drift: float
    owner_team: str
    region: str
    status: StrictSnapshotPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSnapshotPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictSnapshotPolicyStatus) -> bool:
        match self.status:
            case StrictSnapshotPolicyStatus.PLANNED:
                match next_:
                    case StrictSnapshotPolicyStatus.SCHEDULED | StrictSnapshotPolicyStatus.IN_PROGRESS:
                        return True
                return False
            case StrictSnapshotPolicyStatus.SCHEDULED:
                return next_ == StrictSnapshotPolicyStatus.COMPLETED or next_ == StrictSnapshotPolicyStatus.CANCELLED
            case StrictSnapshotPolicyStatus.IN_PROGRESS:
                match next_:
                    case StrictSnapshotPolicyStatus.COMPLETED | StrictSnapshotPolicyStatus.CANCELLED:
                        return True
                return False
            case StrictSnapshotPolicyStatus.COMPLETED:
                return next_ == StrictSnapshotPolicyStatus.CANCELLED
        return False

    def move_to(self, next_: StrictSnapshotPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict snapshot policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict snapshot policy'} {self.code}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> StrictSnapshotPolicy:
        return StrictSnapshotPolicy(
            code=self.code,
            name=self.name,
            drift=self.drift,
            owner_team=self.owner_team,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_snapshot_policy(code: str, name: str) -> StrictSnapshotPolicy:
    """Starts a strict snapshot policy in status planned."""
    return StrictSnapshotPolicy(
        code=code,
        name=name,
        drift=0.0,
        owner_team="",
        region="",
        status=StrictSnapshotPolicyStatus.PLANNED,
    )


class StrictSnapshotPolicyStore(Protocol):
    """Keeps strict snapshot policies by code."""

    def find(self, code: str) -> StrictSnapshotPolicy | None: ...

    def save(self, item: StrictSnapshotPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSnapshotPolicy]: ...


@dataclass
class MemoryStrictSnapshotPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSnapshotPolicy]
    order: list[str]

    def find(self, code: str) -> StrictSnapshotPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSnapshotPolicy) -> None:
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

    def list(self) -> list[StrictSnapshotPolicy]:
        out: list[StrictSnapshotPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_snapshot_policy_store() -> StrictSnapshotPolicyStore:
    return MemoryStrictSnapshotPolicyStore(items={}, order=[])


@dataclass
class CachedStrictSnapshotPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSnapshotPolicyStore
    entries: dict[str, StrictSnapshotPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSnapshotPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSnapshotPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSnapshotPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSnapshotPolicy]:
        return self.inner.list()


def new_cached_strict_snapshot_policy_store(
    inner: MemoryStrictSnapshotPolicyStore,
    ttl: int,
    clock: Clock,
) -> StrictSnapshotPolicyStore:
    return CachedStrictSnapshotPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictSnapshotPolicyQuery:
    """Selects strict snapshot policies. Empty fields match all."""

    owner_team: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSnapshotPolicy) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSnapshotPolicy]) -> list[StrictSnapshotPolicy]:
        matched: list[StrictSnapshotPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_snapshot_policies(
    store: StrictSnapshotPolicyStore,
    query: StrictSnapshotPolicyQuery,
) -> list[StrictSnapshotPolicy]:
    return query.apply(store.list())


@dataclass
class StrictSnapshotPolicyView:
    """How screens and exports show a strict snapshot policy."""

    code: str
    name: str
    drift_text: str
    owner_team: str
    region_text: str
    status_label: str


def to_strict_snapshot_policy_view(item: StrictSnapshotPolicy) -> StrictSnapshotPolicyView:
    return StrictSnapshotPolicyView(
        code=item.code,
        name=item.name,
        drift_text=format(item.drift, ".2f"),
        owner_team=truncate(item.owner_team, 120),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_strict_snapshot_policy_views(items: list[StrictSnapshotPolicy]) -> list[StrictSnapshotPolicyView]:
    views: list[StrictSnapshotPolicyView] = []
    for item in items:
        views.append(to_strict_snapshot_policy_view(item))
    return views


def sum_strict_snapshot_policy_view(view: StrictSnapshotPolicyView) -> float:
    parsed_drift = float(view.drift_text)
    return parsed_drift


@dataclass
class StrictSnapshotPolicyReport:
    """Totals of strict snapshot policies by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_strict_snapshot_policy_report(
    title: str,
    items: list[StrictSnapshotPolicy],
    clock: Clock,
) -> StrictSnapshotPolicyReport:
    groups: dict[str, list[StrictSnapshotPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictSnapshotPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StrictSnapshotPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_snapshot_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_strict_snapshot_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-snapshot-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_strict_snapshot_policy(score: float) -> str:
    """Names the band a strict snapshot policy score falls in."""
    if score < 2.9:
        return "watch"
    if score < 60.3:
        return "minimal"
    if score < 83.0:
        return "medium"
    if score < 88.6:
        return "ok"
    return "critical"


def normalize_strict_snapshot_policy_code(code: str) -> str:
    """Puts a strict snapshot policy code in its canonical SSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSP-"):
        return clean
    return f"SSP-{clean.replace(' ', '-')}"
