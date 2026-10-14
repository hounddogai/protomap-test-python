"""Rolling deployment claims: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingDeploymentClaimStatus(StrEnum):
    """Where a rolling deployment claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingDeploymentClaim:
    """One rolling deployment claim, with what the planners need to act on it."""

    code: str
    title: str
    pinned: bool
    model_id: str
    reviewer: str
    name: str
    batch_size: int
    timezone: str
    status: RollingDeploymentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDeploymentClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingDeploymentClaimStatus) -> bool:
        match self.status:
            case RollingDeploymentClaimStatus.REQUESTED:
                return next_ == RollingDeploymentClaimStatus.GRANTED or next_ == RollingDeploymentClaimStatus.REVOKED
            case RollingDeploymentClaimStatus.GRANTED:
                return next_ == RollingDeploymentClaimStatus.REVOKED or next_ == RollingDeploymentClaimStatus.EXPIRED
            case RollingDeploymentClaimStatus.REVOKED:
                return next_ == RollingDeploymentClaimStatus.EXPIRED
        return False

    def move_to(self, next_: RollingDeploymentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling deployment claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> RollingDeploymentClaim:
        return RollingDeploymentClaim(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            model_id=self.model_id,
            reviewer=self.reviewer,
            name=self.name,
            batch_size=self.batch_size,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_deployment_claim(code: str, title: str) -> RollingDeploymentClaim:
    """Starts a rolling deployment claim in status requested."""
    return RollingDeploymentClaim(
        code=code,
        title=title,
        pinned=False,
        model_id="",
        reviewer="",
        name="",
        batch_size=0,
        timezone="",
        status=RollingDeploymentClaimStatus.REQUESTED,
    )


class RollingDeploymentClaimStore(Protocol):
    """Keeps rolling deployment claims by code."""

    def find(self, code: str) -> RollingDeploymentClaim | None: ...

    def save(self, item: RollingDeploymentClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDeploymentClaim]: ...


@dataclass
class MemoryRollingDeploymentClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDeploymentClaim]
    order: list[str]

    def find(self, code: str) -> RollingDeploymentClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDeploymentClaim) -> None:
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

    def list(self) -> list[RollingDeploymentClaim]:
        out: list[RollingDeploymentClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_deployment_claim_store() -> RollingDeploymentClaimStore:
    return MemoryRollingDeploymentClaimStore(items={}, order=[])


@dataclass
class CachedRollingDeploymentClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDeploymentClaimStore
    entries: dict[str, RollingDeploymentClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDeploymentClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDeploymentClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDeploymentClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDeploymentClaim]:
        return self.inner.list()


def new_cached_rolling_deployment_claim_store(
    inner: MemoryRollingDeploymentClaimStore,
    ttl: int,
    clock: Clock,
) -> RollingDeploymentClaimStore:
    return CachedRollingDeploymentClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDeploymentClaimQuery:
    """Selects rolling deployment claims. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDeploymentClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDeploymentClaim]) -> list[RollingDeploymentClaim]:
        matched: list[RollingDeploymentClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_deployment_claims(
    store: RollingDeploymentClaimStore,
    query: RollingDeploymentClaimQuery,
) -> list[RollingDeploymentClaim]:
    return query.apply(store.list())


@dataclass
class RollingDeploymentClaimReport:
    """Totals of rolling deployment claims by title."""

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


def build_rolling_deployment_claim_report(
    title: str,
    items: list[RollingDeploymentClaim],
    clock: Clock,
) -> RollingDeploymentClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingDeploymentClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_deployment_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_deployment_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_deployment_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_rolling_deployment_claim(score: float) -> str:
    """Names the band a rolling deployment claim score falls in."""
    if score < 30.9:
        return "elevated"
    if score < 58.2:
        return "critical"
    return "medium"
