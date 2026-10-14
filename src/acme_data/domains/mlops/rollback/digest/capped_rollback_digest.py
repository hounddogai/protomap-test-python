"""Capped rollback digests: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.audit.pending_training_run_policy import (
    classify_pending_training_run_policy,
)
from acme_data.domains.mlops.training_run.audit.rolling_training_run_forecast import RollingTrainingRunForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedRollbackDigestStatus(StrEnum):
    """Where a capped rollback digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedRollbackDigest:
    """The record of a capped rollback digest and its current status."""

    code: str
    name: str
    attempts: int
    attributes: dict[str, str]
    owner_team: str
    description: str
    bytes_scanned: int
    owner_id: str
    column: str
    status: CappedRollbackDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRollbackDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedRollbackDigestStatus) -> bool:
        match self.status:
            case CappedRollbackDigestStatus.REQUESTED:
                match next_:
                    case CappedRollbackDigestStatus.GRANTED | CappedRollbackDigestStatus.REVOKED:
                        return True
                return False
            case CappedRollbackDigestStatus.GRANTED:
                return next_ == CappedRollbackDigestStatus.EXPIRED
            case CappedRollbackDigestStatus.REVOKED:
                return next_ == CappedRollbackDigestStatus.EXPIRED
        return False

    def move_to(self, next_: CappedRollbackDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rollback digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped rollback digest'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(float(self.attempts) * float(self.bytes_scanned), 2)

    def copy(self) -> CappedRollbackDigest:
        return CappedRollbackDigest(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            attributes=self.attributes,
            owner_team=self.owner_team,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            owner_id=self.owner_id,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_rollback_digest(code: str, name: str) -> CappedRollbackDigest:
    """Starts a capped rollback digest in status requested."""
    return CappedRollbackDigest(
        code=code,
        name=name,
        attempts=0,
        attributes={},
        owner_team="",
        description="",
        bytes_scanned=0,
        owner_id="",
        column="",
        status=CappedRollbackDigestStatus.REQUESTED,
    )


class CappedRollbackDigestStore(Protocol):
    """Keeps capped rollback digests by code."""

    def find(self, code: str) -> CappedRollbackDigest | None: ...

    def save(self, item: CappedRollbackDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRollbackDigest]: ...


@dataclass
class MemoryCappedRollbackDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRollbackDigest]
    order: list[str]

    def find(self, code: str) -> CappedRollbackDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRollbackDigest) -> None:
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

    def list(self) -> list[CappedRollbackDigest]:
        out: list[CappedRollbackDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_rollback_digest_store() -> CappedRollbackDigestStore:
    return MemoryCappedRollbackDigestStore(items={}, order=[])


@dataclass
class CachedCappedRollbackDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRollbackDigestStore
    entries: dict[str, CappedRollbackDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRollbackDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRollbackDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRollbackDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRollbackDigest]:
        return self.inner.list()


def new_cached_capped_rollback_digest_store(
    inner: MemoryCappedRollbackDigestStore,
    ttl: int,
    clock: Clock,
) -> CappedRollbackDigestStore:
    return CachedCappedRollbackDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRollbackDigestQuery:
    """Selects capped rollback digests. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRollbackDigest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRollbackDigest]) -> list[CappedRollbackDigest]:
        matched: list[CappedRollbackDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_rollback_digests(
    store: CappedRollbackDigestStore,
    query: CappedRollbackDigestQuery,
) -> list[CappedRollbackDigest]:
    return query.apply(store.list())


class CappedRollbackDigestAdjuster(Protocol):
    """One step of the capped rollback digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedRollbackDigest, value: float) -> float: ...


@dataclass
class FlaggedCappedRollbackDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedRollbackDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedRollbackDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedRollbackDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedRollbackDigestAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: CappedRollbackDigest, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class CappedRollbackDigestEngine:
    """Runs the capped rollback digest steps in order and keeps a trace of each."""

    steps: list[CappedRollbackDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedRollbackDigest) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedRollbackDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_rollback_digest_engine(flags: Registry) -> CappedRollbackDigestEngine:
    return CappedRollbackDigestEngine(
        steps=[FlaggedCappedRollbackDigestAdjuster(flags=flags, flag="capped-rollback-digest-capped", percent=-9.6), CapCappedRollbackDigestAdjuster(cap=24191.0), CappedRollbackDigestAttemptsOffsetAdjuster(weight=0.18)],
        trace=[],
        floor=2.3,
        ceiling=21648.1,
    )


@dataclass
class CappedRollbackDigestView:
    """How screens and exports show a capped rollback digest."""

    code: str
    name: str
    attempts: str
    owner_team_text: str
    description: str
    bytes_scanned: str
    owner_id: str
    column_text: str
    status_label: str


def to_capped_rollback_digest_view(item: CappedRollbackDigest) -> CappedRollbackDigestView:
    return CappedRollbackDigestView(
        code=item.code,
        name=truncate(item.name, 40),
        attempts=str(item.attempts),
        owner_team_text=item.owner_team,
        description=truncate(item.description, 80),
        bytes_scanned=str(item.bytes_scanned),
        owner_id=truncate(item.owner_id, 80),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_capped_rollback_digest_views(items: list[CappedRollbackDigest]) -> list[CappedRollbackDigestView]:
    views: list[CappedRollbackDigestView] = []
    for item in items:
        views.append(to_capped_rollback_digest_view(item))
    return views


def sum_capped_rollback_digest_view(view: CappedRollbackDigestView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_attempts) + float(parsed_bytes_scanned)


@dataclass
class CappedRollbackDigestReport:
    """Totals of capped rollback digests by owner team."""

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


def build_capped_rollback_digest_report(
    title: str,
    items: list[CappedRollbackDigest],
    clock: Clock,
) -> CappedRollbackDigestReport:
    groups: dict[str, list[CappedRollbackDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedRollbackDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return CappedRollbackDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_capped_rollback_digest_code(code: str) -> str:
    """Puts a capped rollback digest code in its canonical CRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRD-"):
        return clean
    return f"CRD-{clean.replace(' ', '-')}"


def classify_capped_rollback_digest(score: float) -> str:
    """Names the band a capped rollback digest score falls in."""
    if score < 11.6:
        return "high"
    if score < 47.3:
        return "ok"
    if score < 64.1:
        return "low"
    return "critical"


def summarize_rolling_training_run_forecasts_for_digest(
    items: list[RollingTrainingRunForecast],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_capped_rollback_digests_from_forecast(
    items: list[RollingTrainingRunForecast],
) -> list[CappedRollbackDigest]:
    out: list[CappedRollbackDigest] = []
    for item in items:
        derived = new_capped_rollback_digest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_capped_rollback_digest_extra(item: CappedRollbackDigest) -> str:
    return classify_pending_training_run_policy(item.adjusted_exposure())
