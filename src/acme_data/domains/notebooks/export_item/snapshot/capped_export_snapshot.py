"""Capped export snapshots: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.agreement.primary_snapshot_forecast import PrimarySnapshotForecast
from acme_data.domains.notebooks.snapshot.agreement.strict_snapshot_ledger import classify_strict_snapshot_ledger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class CappedExportSnapshotStatus(StrEnum):
    """Where a capped export snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedExportSnapshot:
    """A capped export snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    expires_at: int
    phone: str
    batch_size: int
    region: str
    source: str
    status: CappedExportSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExportSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedExportSnapshotStatus) -> bool:
        match self.status:
            case CappedExportSnapshotStatus.OPEN:
                return next_ == CappedExportSnapshotStatus.RESOLVED or next_ == CappedExportSnapshotStatus.REOPENED
            case CappedExportSnapshotStatus.IN_REVIEW:
                return next_ == CappedExportSnapshotStatus.REOPENED
            case CappedExportSnapshotStatus.RESOLVED:
                return next_ == CappedExportSnapshotStatus.ARCHIVED
            case CappedExportSnapshotStatus.REOPENED:
                match next_:
                    case CappedExportSnapshotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedExportSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped export snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(float(self.batch_size) * float(self.expires_at), 2)

    def copy(self) -> CappedExportSnapshot:
        return CappedExportSnapshot(
            code=self.code,
            label=self.label,
            score=self.score,
            expires_at=self.expires_at,
            phone=self.phone,
            batch_size=self.batch_size,
            region=self.region,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_export_snapshot(code: str, label: str) -> CappedExportSnapshot:
    """Starts a capped export snapshot in status open."""
    return CappedExportSnapshot(
        code=code,
        label=label,
        score=0.0,
        expires_at=0,
        phone="",
        batch_size=0,
        region="",
        source="",
        status=CappedExportSnapshotStatus.OPEN,
    )


class CappedExportSnapshotRule(Protocol):
    """A rule a capped export snapshot must pass. Check returns its problems, or none."""

    def check(self, item: CappedExportSnapshot) -> list[str]: ...


@dataclass
class CappedExportSnapshotRequiredCodeRule:
    message: str

    def check(self, item: CappedExportSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExportSnapshotLabelLengthRule:
    max_length: int

    def check(self, item: CappedExportSnapshot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExportSnapshotScoreRangeRule:
    min: float
    max: float

    def check(self, item: CappedExportSnapshot) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class CappedExportSnapshotRequiredPhoneRule:
    message: str

    def check(self, item: CappedExportSnapshot) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExportSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: CappedExportSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExportSnapshotAllowedRegionRule:
    allowed: list[str]

    def check(self, item: CappedExportSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is expired"]
        return []


@dataclass
class CappedExportSnapshotValidator:
    """Runs every rule of a capped export snapshot."""

    rules: list[CappedExportSnapshotRule]

    def validate(self, item: CappedExportSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedExportSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExportSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_export_snapshot_validator() -> CappedExportSnapshotValidator:
    return CappedExportSnapshotValidator(
        rules=[CappedExportSnapshotRequiredCodeRule(message="capped export snapshot needs an entry"), CappedExportSnapshotLabelLengthRule(max_length=64), CappedExportSnapshotScoreRangeRule(min=4.2, max=1231.3), CappedExportSnapshotRequiredPhoneRule(message="capped export snapshot needs an entry"), CappedExportSnapshotCodeLengthRule(max_length=64), CappedExportSnapshotAllowedRegionRule(allowed=["tiered", "regional", "primary"])],
    )


class CappedExportSnapshotStore(Protocol):
    """Keeps capped export snapshots by code."""

    def find(self, code: str) -> CappedExportSnapshot | None: ...

    def save(self, item: CappedExportSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExportSnapshot]: ...


@dataclass
class MemoryCappedExportSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExportSnapshot]
    order: list[str]

    def find(self, code: str) -> CappedExportSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExportSnapshot) -> None:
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

    def list(self) -> list[CappedExportSnapshot]:
        out: list[CappedExportSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_export_snapshot_store() -> CappedExportSnapshotStore:
    return MemoryCappedExportSnapshotStore(items={}, order=[])


@dataclass
class CachedCappedExportSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExportSnapshotStore
    entries: dict[str, CappedExportSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExportSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExportSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExportSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExportSnapshot]:
        return self.inner.list()


def new_cached_capped_export_snapshot_store(
    inner: MemoryCappedExportSnapshotStore,
    ttl: int,
    clock: Clock,
) -> CappedExportSnapshotStore:
    return CachedCappedExportSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExportSnapshotQuery:
    """Selects capped export snapshots. Empty fields match all."""

    region: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExportSnapshot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExportSnapshot]) -> list[CappedExportSnapshot]:
        matched: list[CappedExportSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_export_snapshots(
    store: CappedExportSnapshotStore,
    query: CappedExportSnapshotQuery,
) -> list[CappedExportSnapshot]:
    return query.apply(store.list())


@dataclass
class CappedExportSnapshotView:
    """How screens and exports show a capped export snapshot."""

    code_text: str
    label: str
    score: str
    expires_at_text: str
    phone: str
    batch_size_text: str
    region: str
    source: str
    status_label: str


def to_capped_export_snapshot_view(item: CappedExportSnapshot) -> CappedExportSnapshotView:
    return CappedExportSnapshotView(
        code_text=item.code,
        label=item.label,
        score=format(item.score, ".2f"),
        expires_at_text=str(item.expires_at),
        phone=truncate(item.phone, 80),
        batch_size_text=str(item.batch_size),
        region=item.region,
        source=truncate(item.source, 120),
        status_label=f"{item.status}".upper(),
    )


def to_capped_export_snapshot_views(items: list[CappedExportSnapshot]) -> list[CappedExportSnapshotView]:
    views: list[CappedExportSnapshotView] = []
    for item in items:
        views.append(to_capped_export_snapshot_view(item))
    return views


def sum_capped_export_snapshot_view(view: CappedExportSnapshotView) -> float:
    parsed_score = float(view.score)
    parsed_expires_at = int(view.expires_at_text)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_score + float(parsed_expires_at) + float(parsed_batch_size)


@dataclass
class CappedExportSnapshotDesk:
    """Moves capped export snapshots through their life cycle and keeps a journal of what it did."""

    store: CappedExportSnapshotStore
    validator: CappedExportSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped export snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedExportSnapshotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped export snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedExportSnapshotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_export_snapshot_desk(store: CappedExportSnapshotStore, clock: Clock) -> CappedExportSnapshotDesk:
    return CappedExportSnapshotDesk(
        store=store,
        validator=default_capped_export_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def classify_capped_export_snapshot(score: float) -> str:
    """Names the band a capped export snapshot score falls in."""
    if score < 14.2:
        return "low"
    if score < 33.4:
        return "watch"
    if score < 37.4:
        return "minimal"
    if score < 91.1:
        return "elevated"
    return "ok"


def capped_export_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22712.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22712.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_snapshot_forecasts_for_snapshot(items: list[PrimarySnapshotForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_capped_export_snapshots_from_forecast(
    items: list[PrimarySnapshotForecast],
) -> list[CappedExportSnapshot]:
    out: list[CappedExportSnapshot] = []
    for item in items:
        derived = new_capped_export_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_capped_export_snapshot(item: CappedExportSnapshot) -> str:
    return classify_strict_snapshot_ledger(item.projected_volume())
