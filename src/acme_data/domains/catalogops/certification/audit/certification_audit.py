"""Certification audits: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CertificationAuditStatus(StrEnum):
    """Where a certification audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CertificationAudit:
    """A certification audit. Its code is unique within a tenant."""

    code: str
    title: str
    schema_version: int
    retries: int
    limit: int
    duration_minutes: int
    visible: bool
    weight: float
    window_days: int
    status: CertificationAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CertificationAuditStatus) -> bool:
        match self.status:
            case CertificationAuditStatus.OPEN:
                return next_ == CertificationAuditStatus.REOPENED
            case CertificationAuditStatus.IN_REVIEW:
                return next_ == CertificationAuditStatus.REOPENED
            case CertificationAuditStatus.RESOLVED:
                return next_ == CertificationAuditStatus.ARCHIVED
            case CertificationAuditStatus.REOPENED:
                return next_ == CertificationAuditStatus.ARCHIVED
        return False

    def move_to(self, next_: CertificationAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.duration_minutes) - float(self.limit), 2)

    def copy(self) -> CertificationAudit:
        return CertificationAudit(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            retries=self.retries,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            visible=self.visible,
            weight=self.weight,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_certification_audit(code: str, title: str) -> CertificationAudit:
    """Starts a certification audit in status open."""
    return CertificationAudit(
        code=code,
        title=title,
        schema_version=0,
        retries=0,
        limit=0,
        duration_minutes=0,
        visible=False,
        weight=0.0,
        window_days=0,
        status=CertificationAuditStatus.OPEN,
    )


class CertificationAuditStore(Protocol):
    """Keeps certification audits by code."""

    def find(self, code: str) -> CertificationAudit | None: ...

    def save(self, item: CertificationAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationAudit]: ...


@dataclass
class MemoryCertificationAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationAudit]
    order: list[str]

    def find(self, code: str) -> CertificationAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationAudit) -> None:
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

    def list(self) -> list[CertificationAudit]:
        out: list[CertificationAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_audit_store() -> CertificationAuditStore:
    return MemoryCertificationAuditStore(items={}, order=[])


@dataclass
class CachedCertificationAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationAuditStore
    entries: dict[str, CertificationAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationAudit]:
        return self.inner.list()


def new_cached_certification_audit_store(
    inner: MemoryCertificationAuditStore,
    ttl: int,
    clock: Clock,
) -> CertificationAuditStore:
    return CachedCertificationAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationAuditQuery:
    """Selects certification audits. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationAudit]) -> list[CertificationAudit]:
        matched: list[CertificationAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_audits(
    store: CertificationAuditStore,
    query: CertificationAuditQuery,
) -> list[CertificationAudit]:
    return query.apply(store.list())


class CertificationAuditFactor(Protocol):
    """One step of the certification audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationAudit, value: float) -> float: ...


@dataclass
class CertificationAuditLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: CertificationAudit, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class RoundingCertificationAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCertificationAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationAuditEngine:
    """Runs the certification audit steps in order and keeps a trace of each."""

    steps: list[CertificationAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationAudit) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[CertificationAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_audit_engine(flags: Registry) -> CertificationAuditEngine:
    return CertificationAuditEngine(
        steps=[CertificationAuditLimitOffsetAdjuster(weight=0.96), RoundingCertificationAuditAdjuster(step=0.05), FlaggedCertificationAuditAdjuster(flags=flags, flag="certification-audit-batched", percent=-7.1)],
        trace=[],
        floor=0.2,
        ceiling=46214.2,
    )


def merge_certification_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_certification_audit(score: float) -> str:
    """Names the band a certification audit score falls in."""
    if score < 2.4:
        return "medium"
    if score < 20.2:
        return "ok"
    if score < 52.8:
        return "elevated"
    return "low"
