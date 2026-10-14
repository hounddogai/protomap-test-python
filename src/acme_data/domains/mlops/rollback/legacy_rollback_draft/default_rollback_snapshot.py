"""Default rollback snapshots: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultRollbackSnapshotStatus(StrEnum):
    """Where a default rollback snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultRollbackSnapshot:
    """One default rollback snapshot, with what the planners need to act on it."""

    code: str
    label: str
    locale: str
    segment: str
    margin: float
    summary: str
    status: DefaultRollbackSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultRollbackSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultRollbackSnapshotStatus) -> bool:
        match self.status:
            case DefaultRollbackSnapshotStatus.IDLE:
                return next_ == DefaultRollbackSnapshotStatus.STOPPED
            case DefaultRollbackSnapshotStatus.WARMING:
                match next_:
                    case DefaultRollbackSnapshotStatus.DRAINING | DefaultRollbackSnapshotStatus.STOPPED:
                        return True
                return False
            case DefaultRollbackSnapshotStatus.READY:
                match next_:
                    case DefaultRollbackSnapshotStatus.DRAINING | DefaultRollbackSnapshotStatus.STOPPED:
                        return True
                return False
            case DefaultRollbackSnapshotStatus.DRAINING:
                return next_ == DefaultRollbackSnapshotStatus.STOPPED
        return False

    def move_to(self, next_: DefaultRollbackSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default rollback snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> DefaultRollbackSnapshot:
        return DefaultRollbackSnapshot(
            code=self.code,
            label=self.label,
            locale=self.locale,
            segment=self.segment,
            margin=self.margin,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_rollback_snapshot(code: str, label: str) -> DefaultRollbackSnapshot:
    """Starts a default rollback snapshot in status idle."""
    return DefaultRollbackSnapshot(
        code=code,
        label=label,
        locale="",
        segment="",
        margin=0.0,
        summary="",
        status=DefaultRollbackSnapshotStatus.IDLE,
    )


class DefaultRollbackSnapshotRule(Protocol):
    """A rule a default rollback snapshot must pass. Check returns its problems, or none."""

    def check(self, item: DefaultRollbackSnapshot) -> list[str]: ...


@dataclass
class DefaultRollbackSnapshotRequiredLabelRule:
    message: str

    def check(self, item: DefaultRollbackSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRollbackSnapshotLocaleLengthRule:
    max_length: int

    def check(self, item: DefaultRollbackSnapshot) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultRollbackSnapshotRequiredCodeRule:
    message: str

    def check(self, item: DefaultRollbackSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRollbackSnapshotMarginRangeRule:
    min: float
    max: float

    def check(self, item: DefaultRollbackSnapshot) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultRollbackSnapshotValidator:
    """Runs every rule of a default rollback snapshot."""

    rules: list[DefaultRollbackSnapshotRule]

    def validate(self, item: DefaultRollbackSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultRollbackSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultRollbackSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_rollback_snapshot_validator() -> DefaultRollbackSnapshotValidator:
    return DefaultRollbackSnapshotValidator(
        rules=[DefaultRollbackSnapshotRequiredLabelRule(message="default rollback snapshot needs an entry"), DefaultRollbackSnapshotLocaleLengthRule(max_length=64), DefaultRollbackSnapshotRequiredCodeRule(message="default rollback snapshot needs this field"), DefaultRollbackSnapshotMarginRangeRule(min=0.9, max=3733.9)],
    )


class DefaultRollbackSnapshotStore(Protocol):
    """Keeps default rollback snapshots by code."""

    def find(self, code: str) -> DefaultRollbackSnapshot | None: ...

    def save(self, item: DefaultRollbackSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultRollbackSnapshot]: ...


@dataclass
class MemoryDefaultRollbackSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultRollbackSnapshot]
    order: list[str]

    def find(self, code: str) -> DefaultRollbackSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultRollbackSnapshot) -> None:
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

    def list(self) -> list[DefaultRollbackSnapshot]:
        out: list[DefaultRollbackSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_rollback_snapshot_store() -> DefaultRollbackSnapshotStore:
    return MemoryDefaultRollbackSnapshotStore(items={}, order=[])


@dataclass
class CachedDefaultRollbackSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultRollbackSnapshotStore
    entries: dict[str, DefaultRollbackSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultRollbackSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultRollbackSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultRollbackSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultRollbackSnapshot]:
        return self.inner.list()


def new_cached_default_rollback_snapshot_store(
    inner: MemoryDefaultRollbackSnapshotStore,
    ttl: int,
    clock: Clock,
) -> DefaultRollbackSnapshotStore:
    return CachedDefaultRollbackSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultRollbackSnapshotQuery:
    """Selects default rollback snapshots. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultRollbackSnapshot) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultRollbackSnapshot]) -> list[DefaultRollbackSnapshot]:
        matched: list[DefaultRollbackSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_rollback_snapshots(
    store: DefaultRollbackSnapshotStore,
    query: DefaultRollbackSnapshotQuery,
) -> list[DefaultRollbackSnapshot]:
    return query.apply(store.list())


@dataclass
class DefaultRollbackSnapshotView:
    """How screens and exports show a default rollback snapshot."""

    code: str
    label_text: str
    locale: str
    segment: str
    margin_text: str
    summary: str
    status_label: str


def to_default_rollback_snapshot_view(item: DefaultRollbackSnapshot) -> DefaultRollbackSnapshotView:
    return DefaultRollbackSnapshotView(
        code=truncate(item.code, 120),
        label_text=item.label,
        locale=item.locale,
        segment=truncate(item.segment, 120),
        margin_text=format(item.margin, ".2f"),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_default_rollback_snapshot_views(items: list[DefaultRollbackSnapshot]) -> list[DefaultRollbackSnapshotView]:
    views: list[DefaultRollbackSnapshotView] = []
    for item in items:
        views.append(to_default_rollback_snapshot_view(item))
    return views


def sum_default_rollback_snapshot_view(view: DefaultRollbackSnapshotView) -> float:
    parsed_margin = float(view.margin_text)
    return parsed_margin


def default_rollback_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def default_rollback_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_rollback_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-rollback-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
