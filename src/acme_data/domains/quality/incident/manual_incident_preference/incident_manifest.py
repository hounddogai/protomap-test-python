"""Incident manifests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentManifestStatus(StrEnum):
    """Where a incident manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IncidentManifest:
    """The record of a incident manifest and its current status."""

    code: str
    title: str
    contact_email: str
    name: str
    model_id: str
    duration_minutes: int
    ratio: float
    status: IncidentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IncidentManifestStatus) -> bool:
        match self.status:
            case IncidentManifestStatus.IDLE:
                return next_ == IncidentManifestStatus.WARMING
            case IncidentManifestStatus.WARMING:
                return next_ == IncidentManifestStatus.STOPPED
            case IncidentManifestStatus.READY:
                return next_ == IncidentManifestStatus.STOPPED
            case IncidentManifestStatus.DRAINING:
                match next_:
                    case IncidentManifestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_total(self) -> float:
        return round(self.ratio * float(self.duration_minutes), 2)

    def copy(self) -> IncidentManifest:
        return IncidentManifest(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            name=self.name,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_incident_manifest(code: str, title: str) -> IncidentManifest:
    """Starts a incident manifest in status idle."""
    return IncidentManifest(
        code=code,
        title=title,
        contact_email="",
        name="",
        model_id="",
        duration_minutes=0,
        ratio=0.0,
        status=IncidentManifestStatus.IDLE,
    )


class IncidentManifestStore(Protocol):
    """Keeps incident manifests by code."""

    def find(self, code: str) -> IncidentManifest | None: ...

    def save(self, item: IncidentManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentManifest]: ...


@dataclass
class MemoryIncidentManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentManifest]
    order: list[str]

    def find(self, code: str) -> IncidentManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentManifest) -> None:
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

    def list(self) -> list[IncidentManifest]:
        out: list[IncidentManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_manifest_store() -> IncidentManifestStore:
    return MemoryIncidentManifestStore(items={}, order=[])


@dataclass
class CachedIncidentManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentManifestStore
    entries: dict[str, IncidentManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentManifest]:
        return self.inner.list()


def new_cached_incident_manifest_store(
    inner: MemoryIncidentManifestStore,
    ttl: int,
    clock: Clock,
) -> IncidentManifestStore:
    return CachedIncidentManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentManifestQuery:
    """Selects incident manifests. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentManifest]) -> list[IncidentManifest]:
        matched: list[IncidentManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_manifests(store: IncidentManifestStore, query: IncidentManifestQuery) -> list[IncidentManifest]:
    return query.apply(store.list())


class IncidentManifestStep(Protocol):
    """One step of the incident manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentManifest, value: float) -> float: ...


@dataclass
class MinimumIncidentManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingIncidentManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleIncidentManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: IncidentManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IncidentManifestEngine:
    """Runs the incident manifest steps in order and keeps a trace of each."""

    steps: list[IncidentManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: IncidentManifest) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[IncidentManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_incident_manifest_engine() -> IncidentManifestEngine:
    return IncidentManifestEngine(
        steps=[MinimumIncidentManifestAdjuster(minimum=8.4), RoundingIncidentManifestAdjuster(step=0.5), TitleIncidentManifestAdjuster(factors={"retail": 1.31, "east": 0.96})],
        trace=[],
        floor=2.3,
        ceiling=84300.0,
    )


@dataclass
class IncidentManifestReport:
    """Totals of incident manifests by title."""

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


def build_incident_manifest_report(
    title: str,
    items: list[IncidentManifest],
    clock: Clock,
) -> IncidentManifestReport:
    groups: dict[str, list[IncidentManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return IncidentManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_incident_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def incident_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
