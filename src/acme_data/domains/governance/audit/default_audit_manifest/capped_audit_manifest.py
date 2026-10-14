"""Capped audit manifests: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedAuditManifestStatus(StrEnum):
    """Where a capped audit manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedAuditManifest:
    """One capped audit manifest, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    threshold: float
    duration_minutes: int
    schema_version: int
    currency: str
    rate: float
    reviewer: str
    status: CappedAuditManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAuditManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedAuditManifestStatus) -> bool:
        match self.status:
            case CappedAuditManifestStatus.NEW:
                return next_ == CappedAuditManifestStatus.QUEUED
            case CappedAuditManifestStatus.QUEUED:
                match next_:
                    case CappedAuditManifestStatus.RUNNING:
                        return True
                return False
            case CappedAuditManifestStatus.RUNNING:
                return next_ == CappedAuditManifestStatus.DONE or next_ == CappedAuditManifestStatus.FAILED
            case CappedAuditManifestStatus.DONE:
                match next_:
                    case CappedAuditManifestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAuditManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped audit manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.duration_minutes) + self.threshold, 2)

    def copy(self) -> CappedAuditManifest:
        return CappedAuditManifest(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            threshold=self.threshold,
            duration_minutes=self.duration_minutes,
            schema_version=self.schema_version,
            currency=self.currency,
            rate=self.rate,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_audit_manifest(code: str, label: str) -> CappedAuditManifest:
    """Starts a capped audit manifest in status new."""
    return CappedAuditManifest(
        code=code,
        label=label,
        owner_team="",
        threshold=0.0,
        duration_minutes=0,
        schema_version=0,
        currency="",
        rate=0.0,
        reviewer="",
        status=CappedAuditManifestStatus.NEW,
    )


class CappedAuditManifestStore(Protocol):
    """Keeps capped audit manifests by code."""

    def find(self, code: str) -> CappedAuditManifest | None: ...

    def save(self, item: CappedAuditManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAuditManifest]: ...


@dataclass
class MemoryCappedAuditManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAuditManifest]
    order: list[str]

    def find(self, code: str) -> CappedAuditManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAuditManifest) -> None:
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

    def list(self) -> list[CappedAuditManifest]:
        out: list[CappedAuditManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_audit_manifest_store() -> CappedAuditManifestStore:
    return MemoryCappedAuditManifestStore(items={}, order=[])


@dataclass
class CachedCappedAuditManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAuditManifestStore
    entries: dict[str, CappedAuditManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAuditManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAuditManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAuditManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAuditManifest]:
        return self.inner.list()


def new_cached_capped_audit_manifest_store(
    inner: MemoryCappedAuditManifestStore,
    ttl: int,
    clock: Clock,
) -> CappedAuditManifestStore:
    return CachedCappedAuditManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAuditManifestQuery:
    """Selects capped audit manifests. Empty fields match all."""

    owner_team: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAuditManifest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAuditManifest]) -> list[CappedAuditManifest]:
        matched: list[CappedAuditManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_audit_manifests(
    store: CappedAuditManifestStore,
    query: CappedAuditManifestQuery,
) -> list[CappedAuditManifest]:
    return query.apply(store.list())


class CappedAuditManifestFactor(Protocol):
    """One step of the capped audit manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAuditManifest, value: float) -> float: ...


@dataclass
class CappedAuditManifestDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: CappedAuditManifest, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumCappedAuditManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedAuditManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCappedAuditManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedAuditManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamCappedAuditManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: CappedAuditManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCappedAuditManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedAuditManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedAuditManifestEngine:
    """Runs the capped audit manifest steps in order and keeps a trace of each."""

    steps: list[CappedAuditManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedAuditManifest) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[CappedAuditManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_audit_manifest_engine() -> CappedAuditManifestEngine:
    return CappedAuditManifestEngine(
        steps=[CappedAuditManifestDurationMinutesOffsetAdjuster(weight=1.66), MinimumCappedAuditManifestAdjuster(minimum=22.4), RoundingCappedAuditManifestAdjuster(step=0.05), OwnerTeamCappedAuditManifestAdjuster(factors={"online": 1.21, "west": 0.98}), CapCappedAuditManifestAdjuster(cap=24401.0)],
        trace=[],
        floor=2.8,
        ceiling=74546.2,
    )


@dataclass
class CappedAuditManifestView:
    """How screens and exports show a capped audit manifest."""

    code: str
    label: str
    owner_team: str
    threshold: str
    duration_minutes: str
    schema_version_text: str
    currency_text: str
    rate: str
    reviewer: str
    status_label: str


def to_capped_audit_manifest_view(item: CappedAuditManifest) -> CappedAuditManifestView:
    return CappedAuditManifestView(
        code=truncate(item.code, 64),
        label=item.label,
        owner_team=item.owner_team,
        threshold=format(item.threshold, ".2f"),
        duration_minutes=str(item.duration_minutes),
        schema_version_text=str(item.schema_version),
        currency_text=item.currency,
        rate=format(item.rate, ".2f"),
        reviewer=truncate(item.reviewer, 40),
        status_label=f"{item.status}".upper(),
    )


def to_capped_audit_manifest_views(items: list[CappedAuditManifest]) -> list[CappedAuditManifestView]:
    views: list[CappedAuditManifestView] = []
    for item in items:
        views.append(to_capped_audit_manifest_view(item))
    return views


def sum_capped_audit_manifest_view(view: CappedAuditManifestView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_threshold + float(parsed_duration_minutes) + float(parsed_schema_version)


@dataclass
class CappedAuditManifestReport:
    """Totals of capped audit manifests by owner team."""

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


def build_capped_audit_manifest_report(
    title: str,
    items: list[CappedAuditManifest],
    clock: Clock,
) -> CappedAuditManifestReport:
    groups: dict[str, list[CappedAuditManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedAuditManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return CappedAuditManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_capped_audit_manifest_code(code: str) -> str:
    """Puts a capped audit manifest code in its canonical CAM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CAM-"):
        return clean
    return f"CAM-{clean.replace(' ', '-')}"


def capped_audit_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def capped_audit_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
