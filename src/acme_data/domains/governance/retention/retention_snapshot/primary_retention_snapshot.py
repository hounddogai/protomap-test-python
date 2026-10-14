"""Primary retention snapshots: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.rule.capped_audit_digest import normalize_capped_audit_digest_code
from acme_data.domains.governance.audit.rule.primary_audit_plan import PrimaryAuditPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryRetentionSnapshotStatus(StrEnum):
    """Where a primary retention snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryRetentionSnapshot:
    """A primary retention snapshot as the retention team keeps it."""

    code: str
    label: str
    minimum: float
    channel: str
    window_days: int
    visible: bool
    drift: float
    approved: bool
    row_count: int
    status: PrimaryRetentionSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRetentionSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRetentionSnapshotStatus) -> bool:
        match self.status:
            case PrimaryRetentionSnapshotStatus.OPEN:
                match next_:
                    case PrimaryRetentionSnapshotStatus.IN_REVIEW:
                        return True
                return False
            case PrimaryRetentionSnapshotStatus.IN_REVIEW:
                match next_:
                    case PrimaryRetentionSnapshotStatus.RESOLVED:
                        return True
                return False
            case PrimaryRetentionSnapshotStatus.RESOLVED:
                match next_:
                    case PrimaryRetentionSnapshotStatus.REOPENED | PrimaryRetentionSnapshotStatus.ARCHIVED:
                        return True
                return False
            case PrimaryRetentionSnapshotStatus.REOPENED:
                return next_ == PrimaryRetentionSnapshotStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryRetentionSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary retention snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(float(self.window_days) + float(self.row_count), 2)

    def copy(self) -> PrimaryRetentionSnapshot:
        return PrimaryRetentionSnapshot(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            channel=self.channel,
            window_days=self.window_days,
            visible=self.visible,
            drift=self.drift,
            approved=self.approved,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_retention_snapshot(code: str, label: str) -> PrimaryRetentionSnapshot:
    """Starts a primary retention snapshot in status open."""
    return PrimaryRetentionSnapshot(
        code=code,
        label=label,
        minimum=0.0,
        channel="",
        window_days=0,
        visible=False,
        drift=0.0,
        approved=False,
        row_count=0,
        status=PrimaryRetentionSnapshotStatus.OPEN,
    )


class PrimaryRetentionSnapshotRule(Protocol):
    """A rule a primary retention snapshot must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRetentionSnapshot) -> list[str]: ...


@dataclass
class PrimaryRetentionSnapshotMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryRetentionSnapshot) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class PrimaryRetentionSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryRetentionSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRetentionSnapshotChannelLengthRule:
    max_length: int

    def check(self, item: PrimaryRetentionSnapshot) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRetentionSnapshotRequiredLabelRule:
    message: str

    def check(self, item: PrimaryRetentionSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionSnapshotRequiredCodeRule:
    message: str

    def check(self, item: PrimaryRetentionSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionSnapshotValidator:
    """Runs every rule of a primary retention snapshot."""

    rules: list[PrimaryRetentionSnapshotRule]

    def validate(self, item: PrimaryRetentionSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryRetentionSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRetentionSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_retention_snapshot_validator() -> PrimaryRetentionSnapshotValidator:
    return PrimaryRetentionSnapshotValidator(
        rules=[PrimaryRetentionSnapshotMinimumRangeRule(min=5.8, max=166.8), PrimaryRetentionSnapshotCodeLengthRule(max_length=255), PrimaryRetentionSnapshotChannelLengthRule(max_length=80), PrimaryRetentionSnapshotRequiredLabelRule(message="primary retention snapshot needs this field"), PrimaryRetentionSnapshotRequiredCodeRule(message="primary retention snapshot needs an entry")],
    )


class PrimaryRetentionSnapshotStore(Protocol):
    """Keeps primary retention snapshots by code."""

    def find(self, code: str) -> PrimaryRetentionSnapshot | None: ...

    def save(self, item: PrimaryRetentionSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRetentionSnapshot]: ...


@dataclass
class MemoryPrimaryRetentionSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRetentionSnapshot]
    order: list[str]

    def find(self, code: str) -> PrimaryRetentionSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRetentionSnapshot) -> None:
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

    def list(self) -> list[PrimaryRetentionSnapshot]:
        out: list[PrimaryRetentionSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_retention_snapshot_store() -> PrimaryRetentionSnapshotStore:
    return MemoryPrimaryRetentionSnapshotStore(items={}, order=[])


@dataclass
class CachedPrimaryRetentionSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRetentionSnapshotStore
    entries: dict[str, PrimaryRetentionSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRetentionSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRetentionSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRetentionSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRetentionSnapshot]:
        return self.inner.list()


def new_cached_primary_retention_snapshot_store(
    inner: MemoryPrimaryRetentionSnapshotStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRetentionSnapshotStore:
    return CachedPrimaryRetentionSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRetentionSnapshotQuery:
    """Selects primary retention snapshots. Empty fields match all."""

    channel: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRetentionSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRetentionSnapshot]) -> list[PrimaryRetentionSnapshot]:
        matched: list[PrimaryRetentionSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_retention_snapshots(
    store: PrimaryRetentionSnapshotStore,
    query: PrimaryRetentionSnapshotQuery,
) -> list[PrimaryRetentionSnapshot]:
    return query.apply(store.list())


@dataclass
class PrimaryRetentionSnapshotView:
    """How screens and exports show a primary retention snapshot."""

    code: str
    label: str
    minimum: str
    channel: str
    window_days: str
    visible: str
    drift: str
    approved_text: str
    row_count: str
    status_label: str


def to_primary_retention_snapshot_view(item: PrimaryRetentionSnapshot) -> PrimaryRetentionSnapshotView:
    return PrimaryRetentionSnapshotView(
        code=item.code,
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        channel=item.channel,
        window_days=str(item.window_days),
        visible=f"{item.visible}",
        drift=format(item.drift, ".2f"),
        approved_text=f"{item.approved}",
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_primary_retention_snapshot_views(
    items: list[PrimaryRetentionSnapshot],
) -> list[PrimaryRetentionSnapshotView]:
    views: list[PrimaryRetentionSnapshotView] = []
    for item in items:
        views.append(to_primary_retention_snapshot_view(item))
    return views


def sum_primary_retention_snapshot_view(view: PrimaryRetentionSnapshotView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_window_days = int(view.window_days)
    parsed_drift = float(view.drift)
    return parsed_minimum + float(parsed_window_days) + parsed_drift


def primary_retention_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_retention_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-retention-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_retention_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def primary_retention_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_primary_audit_plans_for_snapshot(items: list[PrimaryAuditPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_primary_retention_snapshots_from_plan(items: list[PrimaryAuditPlan]) -> list[PrimaryRetentionSnapshot]:
    out: list[PrimaryRetentionSnapshot] = []
    for item in items:
        derived = new_primary_retention_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_primary_retention_snapshot(item: PrimaryRetentionSnapshot) -> str:
    return normalize_capped_audit_digest_code(item.code)
