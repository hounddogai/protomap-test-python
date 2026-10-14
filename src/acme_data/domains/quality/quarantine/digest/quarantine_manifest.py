"""Quarantine manifests: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineManifestStatus(StrEnum):
    """Where a quarantine manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QuarantineManifest:
    """A quarantine manifest. Its code is unique within a tenant."""

    code: str
    label: str
    ends_at: int
    starts_at: int
    visible: bool
    created_at: int
    revision: int
    null_ratio: float
    status: QuarantineManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QuarantineManifestStatus) -> bool:
        match self.status:
            case QuarantineManifestStatus.REQUESTED:
                return next_ == QuarantineManifestStatus.GRANTED
            case QuarantineManifestStatus.GRANTED:
                match next_:
                    case QuarantineManifestStatus.EXPIRED:
                        return True
                return False
            case QuarantineManifestStatus.REVOKED:
                return next_ == QuarantineManifestStatus.EXPIRED
        return False

    def move_to(self, next_: QuarantineManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'quarantine manifest'} {self.code}"

    def net_load(self) -> float:
        return round(self.null_ratio + float(self.starts_at), 2)

    def copy(self) -> QuarantineManifest:
        return QuarantineManifest(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            starts_at=self.starts_at,
            visible=self.visible,
            created_at=self.created_at,
            revision=self.revision,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_quarantine_manifest(code: str, label: str) -> QuarantineManifest:
    """Starts a quarantine manifest in status requested."""
    return QuarantineManifest(
        code=code,
        label=label,
        ends_at=0,
        starts_at=0,
        visible=False,
        created_at=0,
        revision=0,
        null_ratio=0.0,
        status=QuarantineManifestStatus.REQUESTED,
    )


class QuarantineManifestRule(Protocol):
    """A rule a quarantine manifest must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineManifest) -> list[str]: ...


@dataclass
class QuarantineManifestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineManifest) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class QuarantineManifestEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineManifest) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineManifestCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineManifest) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class QuarantineManifestValidator:
    """Runs every rule of a quarantine manifest."""

    rules: list[QuarantineManifestRule]

    def validate(self, item: QuarantineManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_manifest_validator() -> QuarantineManifestValidator:
    return QuarantineManifestValidator(
        rules=[QuarantineManifestStartsAtRangeRule(min=80, max=3600), QuarantineManifestEndsAtRangeRule(min=120, max=86400), QuarantineManifestCreatedAtRangeRule(min=32, max=120)],
    )


class QuarantineManifestStore(Protocol):
    """Keeps quarantine manifests by code."""

    def find(self, code: str) -> QuarantineManifest | None: ...

    def save(self, item: QuarantineManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineManifest]: ...


@dataclass
class MemoryQuarantineManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineManifest]
    order: list[str]

    def find(self, code: str) -> QuarantineManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineManifest) -> None:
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

    def list(self) -> list[QuarantineManifest]:
        out: list[QuarantineManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_manifest_store() -> QuarantineManifestStore:
    return MemoryQuarantineManifestStore(items={}, order=[])


@dataclass
class CachedQuarantineManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineManifestStore
    entries: dict[str, QuarantineManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineManifest]:
        return self.inner.list()


def new_cached_quarantine_manifest_store(
    inner: MemoryQuarantineManifestStore,
    ttl: int,
    clock: Clock,
) -> QuarantineManifestStore:
    return CachedQuarantineManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QuarantineManifestQuery:
    """Selects quarantine manifests. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineManifest]) -> list[QuarantineManifest]:
        matched: list[QuarantineManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_manifests(
    store: QuarantineManifestStore,
    query: QuarantineManifestQuery,
) -> list[QuarantineManifest]:
    return query.apply(store.list())


@dataclass
class QuarantineManifestView:
    """How screens and exports show a quarantine manifest."""

    code: str
    label: str
    ends_at: str
    starts_at: str
    visible: str
    created_at: str
    revision_text: str
    null_ratio: str
    status_label: str


def to_quarantine_manifest_view(item: QuarantineManifest) -> QuarantineManifestView:
    return QuarantineManifestView(
        code=item.code,
        label=item.label,
        ends_at=str(item.ends_at),
        starts_at=str(item.starts_at),
        visible=f"{item.visible}",
        created_at=str(item.created_at),
        revision_text=str(item.revision),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_manifest_views(items: list[QuarantineManifest]) -> list[QuarantineManifestView]:
    views: list[QuarantineManifestView] = []
    for item in items:
        views.append(to_quarantine_manifest_view(item))
    return views


def sum_quarantine_manifest_view(view: QuarantineManifestView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_starts_at = int(view.starts_at)
    parsed_created_at = int(view.created_at)
    return float(parsed_ends_at) + float(parsed_starts_at) + float(parsed_created_at)


@dataclass
class QuarantineManifestReport:
    """Totals of quarantine manifests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_quarantine_manifest_report(
    title: str,
    items: list[QuarantineManifest],
    clock: Clock,
) -> QuarantineManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QuarantineManifestDesk:
    """Moves quarantine manifests through their life cycle and keeps a journal of what it did."""

    store: QuarantineManifestStore
    validator: QuarantineManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineManifestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineManifestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_quarantine_manifest_desk(store: QuarantineManifestStore, clock: Clock) -> QuarantineManifestDesk:
    return QuarantineManifestDesk(
        store=store,
        validator=default_quarantine_manifest_validator(),
        clock=clock,
        journal=[],
    )


def quarantine_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def quarantine_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def quarantine_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76354.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76354.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_quarantine_manifest(score: float) -> str:
    """Names the band a quarantine manifest score falls in."""
    if score < 17.2:
        return "elevated"
    if score < 72.2:
        return "minimal"
    if score < 90.2:
        return "low"
    return "critical"
