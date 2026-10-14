"""Chargeback snapshots: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.mapping.pending_warehouse_credit_policy import (
    classify_pending_warehouse_credit_policy,
)
from acme_data.domains.costops.warehouse_credit.mapping.warehouse_credit_slot import WarehouseCreditSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackSnapshotStatus(StrEnum):
    """Where a chargeback snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ChargebackSnapshot:
    """A chargeback snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    minimum: float
    version: int
    threshold: float
    priority: int
    drift: float
    feature_name: str
    status: ChargebackSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ChargebackSnapshotStatus) -> bool:
        match self.status:
            case ChargebackSnapshotStatus.PLANNED:
                return next_ == ChargebackSnapshotStatus.COMPLETED or next_ == ChargebackSnapshotStatus.CANCELLED
            case ChargebackSnapshotStatus.SCHEDULED:
                return next_ == ChargebackSnapshotStatus.CANCELLED
            case ChargebackSnapshotStatus.IN_PROGRESS:
                return next_ == ChargebackSnapshotStatus.COMPLETED or next_ == ChargebackSnapshotStatus.CANCELLED
            case ChargebackSnapshotStatus.COMPLETED:
                match next_:
                    case ChargebackSnapshotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'chargeback snapshot'} {self.code}"

    def net_value(self) -> float:
        return round(self.drift - float(self.version), 2)

    def copy(self) -> ChargebackSnapshot:
        return ChargebackSnapshot(
            code=self.code,
            title=self.title,
            summary=self.summary,
            minimum=self.minimum,
            version=self.version,
            threshold=self.threshold,
            priority=self.priority,
            drift=self.drift,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_chargeback_snapshot(code: str, title: str) -> ChargebackSnapshot:
    """Starts a chargeback snapshot in status planned."""
    return ChargebackSnapshot(
        code=code,
        title=title,
        summary="",
        minimum=0.0,
        version=0,
        threshold=0.0,
        priority=0,
        drift=0.0,
        feature_name="",
        status=ChargebackSnapshotStatus.PLANNED,
    )


class ChargebackSnapshotRule(Protocol):
    """A rule a chargeback snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackSnapshot) -> list[str]: ...


@dataclass
class ChargebackSnapshotRequiredTitleRule:
    message: str

    def check(self, item: ChargebackSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackSnapshotThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackSnapshot) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackSnapshotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ChargebackSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class ChargebackSnapshotFeatureNameLengthRule:
    max_length: int

    def check(self, item: ChargebackSnapshot) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackSnapshotValidator:
    """Runs every rule of a chargeback snapshot."""

    rules: list[ChargebackSnapshotRule]

    def validate(self, item: ChargebackSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_snapshot_validator() -> ChargebackSnapshotValidator:
    return ChargebackSnapshotValidator(
        rules=[ChargebackSnapshotRequiredTitleRule(message="chargeback snapshot needs this field"), ChargebackSnapshotThresholdRangeRule(min=4.4, max=4114.2), ChargebackSnapshotCodePrefixRule(prefix="X"), ChargebackSnapshotAllowedCodeRule(allowed=["default", "weighted", "scheduled"]), ChargebackSnapshotFeatureNameLengthRule(max_length=64)],
    )


class ChargebackSnapshotStore(Protocol):
    """Keeps chargeback snapshots by code."""

    def find(self, code: str) -> ChargebackSnapshot | None: ...

    def save(self, item: ChargebackSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackSnapshot]: ...


@dataclass
class MemoryChargebackSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackSnapshot]
    order: list[str]

    def find(self, code: str) -> ChargebackSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackSnapshot) -> None:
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

    def list(self) -> list[ChargebackSnapshot]:
        out: list[ChargebackSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_snapshot_store() -> ChargebackSnapshotStore:
    return MemoryChargebackSnapshotStore(items={}, order=[])


@dataclass
class CachedChargebackSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackSnapshotStore
    entries: dict[str, ChargebackSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackSnapshot]:
        return self.inner.list()


def new_cached_chargeback_snapshot_store(
    inner: MemoryChargebackSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ChargebackSnapshotStore:
    return CachedChargebackSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackSnapshotQuery:
    """Selects chargeback snapshots. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackSnapshot]) -> list[ChargebackSnapshot]:
        matched: list[ChargebackSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_snapshots(
    store: ChargebackSnapshotStore,
    query: ChargebackSnapshotQuery,
) -> list[ChargebackSnapshot]:
    return query.apply(store.list())


@dataclass
class ChargebackSnapshotView:
    """How screens and exports show a chargeback snapshot."""

    code: str
    title_text: str
    summary: str
    minimum: str
    version: str
    threshold: str
    priority: str
    drift_text: str
    feature_name: str
    status_label: str


def to_chargeback_snapshot_view(item: ChargebackSnapshot) -> ChargebackSnapshotView:
    return ChargebackSnapshotView(
        code=truncate(item.code, 80),
        title_text=item.title,
        summary=item.summary,
        minimum=format(item.minimum, ".2f"),
        version=str(item.version),
        threshold=format(item.threshold, ".2f"),
        priority=str(item.priority),
        drift_text=format(item.drift, ".2f"),
        feature_name=truncate(item.feature_name, 40),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_snapshot_views(items: list[ChargebackSnapshot]) -> list[ChargebackSnapshotView]:
    views: list[ChargebackSnapshotView] = []
    for item in items:
        views.append(to_chargeback_snapshot_view(item))
    return views


def sum_chargeback_snapshot_view(view: ChargebackSnapshotView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_version = int(view.version)
    parsed_threshold = float(view.threshold)
    return parsed_minimum + float(parsed_version) + parsed_threshold


@dataclass
class ChargebackSnapshotReport:
    """Totals of chargeback snapshots by title."""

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


def build_chargeback_snapshot_report(
    title: str,
    items: list[ChargebackSnapshot],
    clock: Clock,
) -> ChargebackSnapshotReport:
    groups: dict[str, list[ChargebackSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return ChargebackSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_chargeback_snapshot(score: float) -> str:
    """Names the band a chargeback snapshot score falls in."""
    if score < 17.5:
        return "watch"
    if score < 32.1:
        return "medium"
    if score < 67.1:
        return "minimal"
    if score < 81.5:
        return "low"
    return "critical"


def normalize_chargeback_snapshot_code(code: str) -> str:
    """Puts a chargeback snapshot code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def chargeback_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def chargeback_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43515.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43515.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_warehouse_credit_slots_for_snapshot(items: list[WarehouseCreditSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_chargeback_snapshots_from_slot(items: list[WarehouseCreditSlot]) -> list[ChargebackSnapshot]:
    out: list[ChargebackSnapshot] = []
    for item in items:
        derived = new_chargeback_snapshot(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_chargeback_snapshot(item: ChargebackSnapshot) -> str:
    return classify_pending_warehouse_credit_policy(item.net_value())
