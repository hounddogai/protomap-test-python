"""Regional connector profiles: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalConnectorProfileStatus(StrEnum):
    """Where a regional connector profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalConnectorProfile:
    """One regional connector profile, with what the planners need to act on it."""

    code: str
    name: str
    dataset_id: str
    window_days: int
    amount: float
    ceiling: float
    status: RegionalConnectorProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConnectorProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalConnectorProfileStatus) -> bool:
        match self.status:
            case RegionalConnectorProfileStatus.REQUESTED:
                match next_:
                    case RegionalConnectorProfileStatus.GRANTED | RegionalConnectorProfileStatus.EXPIRED:
                        return True
                return False
            case RegionalConnectorProfileStatus.GRANTED:
                match next_:
                    case RegionalConnectorProfileStatus.REVOKED:
                        return True
                return False
            case RegionalConnectorProfileStatus.REVOKED:
                match next_:
                    case RegionalConnectorProfileStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalConnectorProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional connector profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(self.ceiling * self.amount, 2)

    def copy(self) -> RegionalConnectorProfile:
        return RegionalConnectorProfile(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            amount=self.amount,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_connector_profile(code: str, name: str) -> RegionalConnectorProfile:
    """Starts a regional connector profile in status requested."""
    return RegionalConnectorProfile(
        code=code,
        name=name,
        dataset_id="",
        window_days=0,
        amount=0.0,
        ceiling=0.0,
        status=RegionalConnectorProfileStatus.REQUESTED,
    )


class RegionalConnectorProfileStore(Protocol):
    """Keeps regional connector profiles by code."""

    def find(self, code: str) -> RegionalConnectorProfile | None: ...

    def save(self, item: RegionalConnectorProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConnectorProfile]: ...


@dataclass
class MemoryRegionalConnectorProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConnectorProfile]
    order: list[str]

    def find(self, code: str) -> RegionalConnectorProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConnectorProfile) -> None:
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

    def list(self) -> list[RegionalConnectorProfile]:
        out: list[RegionalConnectorProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_connector_profile_store() -> RegionalConnectorProfileStore:
    return MemoryRegionalConnectorProfileStore(items={}, order=[])


@dataclass
class CachedRegionalConnectorProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConnectorProfileStore
    entries: dict[str, RegionalConnectorProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConnectorProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConnectorProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConnectorProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConnectorProfile]:
        return self.inner.list()


def new_cached_regional_connector_profile_store(
    inner: MemoryRegionalConnectorProfileStore,
    ttl: int,
    clock: Clock,
) -> RegionalConnectorProfileStore:
    return CachedRegionalConnectorProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConnectorProfileQuery:
    """Selects regional connector profiles. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConnectorProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConnectorProfile]) -> list[RegionalConnectorProfile]:
        matched: list[RegionalConnectorProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_connector_profiles(
    store: RegionalConnectorProfileStore,
    query: RegionalConnectorProfileQuery,
) -> list[RegionalConnectorProfile]:
    return query.apply(store.list())


@dataclass
class RegionalConnectorProfileReport:
    """Totals of regional connector profiles by name."""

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


def build_regional_connector_profile_report(
    title: str,
    items: list[RegionalConnectorProfile],
    clock: Clock,
) -> RegionalConnectorProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalConnectorProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_connector_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_connector_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def regional_connector_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18392.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18392.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_connector_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-connector-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
