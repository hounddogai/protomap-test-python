"""Consent digests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsentDigestStatus(StrEnum):
    """Where a consent digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsentDigest:
    """A consent digest. Its code is unique within a tenant."""

    code: str
    name: str
    drift: float
    attributes: dict[str, str]
    schema_version: int
    capacity: int
    null_ratio: float
    owner_team: str
    limit: int
    status: ConsentDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsentDigestStatus) -> bool:
        match self.status:
            case ConsentDigestStatus.PLANNED:
                match next_:
                    case ConsentDigestStatus.IN_PROGRESS | ConsentDigestStatus.COMPLETED:
                        return True
                return False
            case ConsentDigestStatus.SCHEDULED:
                return next_ == ConsentDigestStatus.COMPLETED
            case ConsentDigestStatus.IN_PROGRESS:
                return next_ == ConsentDigestStatus.COMPLETED or next_ == ConsentDigestStatus.CANCELLED
            case ConsentDigestStatus.COMPLETED:
                match next_:
                    case ConsentDigestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(self.drift * float(self.schema_version), 2)

    def copy(self) -> ConsentDigest:
        return ConsentDigest(
            code=self.code,
            name=self.name,
            drift=self.drift,
            attributes=self.attributes,
            schema_version=self.schema_version,
            capacity=self.capacity,
            null_ratio=self.null_ratio,
            owner_team=self.owner_team,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_consent_digest(code: str, name: str) -> ConsentDigest:
    """Starts a consent digest in status planned."""
    return ConsentDigest(
        code=code,
        name=name,
        drift=0.0,
        attributes={},
        schema_version=0,
        capacity=0,
        null_ratio=0.0,
        owner_team="",
        limit=0,
        status=ConsentDigestStatus.PLANNED,
    )


class ConsentDigestStore(Protocol):
    """Keeps consent digests by code."""

    def find(self, code: str) -> ConsentDigest | None: ...

    def save(self, item: ConsentDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentDigest]: ...


@dataclass
class MemoryConsentDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentDigest]
    order: list[str]

    def find(self, code: str) -> ConsentDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentDigest) -> None:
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

    def list(self) -> list[ConsentDigest]:
        out: list[ConsentDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_digest_store() -> ConsentDigestStore:
    return MemoryConsentDigestStore(items={}, order=[])


@dataclass
class CachedConsentDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentDigestStore
    entries: dict[str, ConsentDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentDigest]:
        return self.inner.list()


def new_cached_consent_digest_store(inner: MemoryConsentDigestStore, ttl: int, clock: Clock) -> ConsentDigestStore:
    return CachedConsentDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentDigestQuery:
    """Selects consent digests. Empty fields match all."""

    owner_team: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentDigest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentDigest]) -> list[ConsentDigest]:
        matched: list[ConsentDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_digests(store: ConsentDigestStore, query: ConsentDigestQuery) -> list[ConsentDigest]:
    return query.apply(store.list())


class ConsentDigestModifier(Protocol):
    """One step of the consent digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentDigest, value: float) -> float: ...


@dataclass
class PercentConsentDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapConsentDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingConsentDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedConsentDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsentDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsentDigestEngine:
    """Runs the consent digest steps in order and keeps a trace of each."""

    steps: list[ConsentDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsentDigest) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ConsentDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consent_digest_engine(flags: Registry) -> ConsentDigestEngine:
    return ConsentDigestEngine(
        steps=[PercentConsentDigestAdjuster(percent=14.7), CapConsentDigestAdjuster(cap=18756.0), RoundingConsentDigestAdjuster(step=1.0), FlaggedConsentDigestAdjuster(flags=flags, flag="consent-digest-fallback", percent=-5.8), TieredConsentDigestAdjuster(bounds=[4456.0, 4498.0, 5520.0], rates=[1.04, 0.83, 0.98])],
        trace=[],
        floor=4.9,
        ceiling=85722.9,
    )


@dataclass
class ConsentDigestReport:
    """Totals of consent digests by owner team."""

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


def build_consent_digest_report(title: str, items: list[ConsentDigest], clock: Clock) -> ConsentDigestReport:
    groups: dict[str, list[ConsentDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return ConsentDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consent_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63045.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63045.0:
            break
        spent += amount
        accepted += 1
    return accepted


def consent_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
