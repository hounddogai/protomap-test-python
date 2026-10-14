"""Join path snapshots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class JoinPathSnapshotStatus(StrEnum):
    """Where a join path snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class JoinPathSnapshot:
    """A join path snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    pinned: bool
    duration_minutes: int
    region: str
    segment: str
    row_count: int
    freshness_hours: int
    category: str
    contact_email: str
    priority: int
    status: JoinPathSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: JoinPathSnapshotStatus) -> bool:
        match self.status:
            case JoinPathSnapshotStatus.OPEN:
                return next_ == JoinPathSnapshotStatus.ARCHIVED
            case JoinPathSnapshotStatus.IN_REVIEW:
                return next_ == JoinPathSnapshotStatus.ARCHIVED
            case JoinPathSnapshotStatus.RESOLVED:
                return next_ == JoinPathSnapshotStatus.REOPENED or next_ == JoinPathSnapshotStatus.ARCHIVED
            case JoinPathSnapshotStatus.REOPENED:
                match next_:
                    case JoinPathSnapshotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(float(self.row_count) + float(self.priority), 2)

    def copy(self) -> JoinPathSnapshot:
        return JoinPathSnapshot(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            duration_minutes=self.duration_minutes,
            region=self.region,
            segment=self.segment,
            row_count=self.row_count,
            freshness_hours=self.freshness_hours,
            category=self.category,
            contact_email=self.contact_email,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_join_path_snapshot(code: str, label: str) -> JoinPathSnapshot:
    """Starts a join path snapshot in status open."""
    return JoinPathSnapshot(
        code=code,
        label=label,
        pinned=False,
        duration_minutes=0,
        region="",
        segment="",
        row_count=0,
        freshness_hours=0,
        category="",
        contact_email="",
        priority=0,
        status=JoinPathSnapshotStatus.OPEN,
    )


class JoinPathSnapshotRule(Protocol):
    """A rule a join path snapshot must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathSnapshot) -> list[str]: ...


@dataclass
class JoinPathSnapshotFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathSnapshot) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class JoinPathSnapshotRegionLengthRule:
    max_length: int

    def check(self, item: JoinPathSnapshot) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathSnapshotRequiredRegionRule:
    message: str

    def check(self, item: JoinPathSnapshot) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathSnapshotRequiredCodeRule:
    message: str

    def check(self, item: JoinPathSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathSnapshotPinnedGuardRule:
    limit: int

    def check(self, item: JoinPathSnapshot) -> list[str]:
        if item.pinned and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while pinned"]
        return []


@dataclass
class JoinPathSnapshotValidator:
    """Runs every rule of a join path snapshot."""

    rules: list[JoinPathSnapshotRule]

    def validate(self, item: JoinPathSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_snapshot_validator() -> JoinPathSnapshotValidator:
    return JoinPathSnapshotValidator(
        rules=[JoinPathSnapshotFreshnessHoursRangeRule(min=80, max=3600), JoinPathSnapshotRegionLengthRule(max_length=80), JoinPathSnapshotRequiredRegionRule(message="join path snapshot needs an entry"), JoinPathSnapshotCodeLengthRule(max_length=86400), JoinPathSnapshotRequiredCodeRule(message="join path snapshot needs a value"), JoinPathSnapshotPinnedGuardRule(limit=3600)],
    )


class JoinPathSnapshotStore(Protocol):
    """Keeps join path snapshots by code."""

    def find(self, code: str) -> JoinPathSnapshot | None: ...

    def save(self, item: JoinPathSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathSnapshot]: ...


@dataclass
class MemoryJoinPathSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathSnapshot]
    order: list[str]

    def find(self, code: str) -> JoinPathSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathSnapshot) -> None:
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

    def list(self) -> list[JoinPathSnapshot]:
        out: list[JoinPathSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_snapshot_store() -> JoinPathSnapshotStore:
    return MemoryJoinPathSnapshotStore(items={}, order=[])


@dataclass
class CachedJoinPathSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathSnapshotStore
    entries: dict[str, JoinPathSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathSnapshot]:
        return self.inner.list()


def new_cached_join_path_snapshot_store(
    inner: MemoryJoinPathSnapshotStore,
    ttl: int,
    clock: Clock,
) -> JoinPathSnapshotStore:
    return CachedJoinPathSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathSnapshotQuery:
    """Selects join path snapshots. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathSnapshot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathSnapshot]) -> list[JoinPathSnapshot]:
        matched: list[JoinPathSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_snapshots(store: JoinPathSnapshotStore, query: JoinPathSnapshotQuery) -> list[JoinPathSnapshot]:
    return query.apply(store.list())


class JoinPathSnapshotStep(Protocol):
    """One step of the join path snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathSnapshot, value: float) -> float: ...


@dataclass
class MinimumJoinPathSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapJoinPathSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionJoinPathSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: JoinPathSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingJoinPathSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class JoinPathSnapshotEngine:
    """Runs the join path snapshot steps in order and keeps a trace of each."""

    steps: list[JoinPathSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: JoinPathSnapshot) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_join_path_snapshot_engine() -> JoinPathSnapshotEngine:
    return JoinPathSnapshotEngine(
        steps=[MinimumJoinPathSnapshotAdjuster(minimum=36.3), CapJoinPathSnapshotAdjuster(cap=38791.0), RegionJoinPathSnapshotAdjuster(factors={"south": 0.74, "north": 1.35, "online": 0.95}), RoundingJoinPathSnapshotAdjuster(step=1.0)],
        trace=[],
        floor=2.7,
        ceiling=83507.6,
    )


@dataclass
class JoinPathSnapshotView:
    """How screens and exports show a join path snapshot."""

    code: str
    label: str
    pinned_text: str
    duration_minutes_text: str
    region: str
    segment: str
    row_count_text: str
    freshness_hours: str
    category_text: str
    contact_email: str
    priority_text: str
    status_label: str


def to_join_path_snapshot_view(item: JoinPathSnapshot) -> JoinPathSnapshotView:
    return JoinPathSnapshotView(
        code=item.code,
        label=item.label,
        pinned_text=f"{item.pinned}",
        duration_minutes_text=str(item.duration_minutes),
        region=item.region,
        segment=item.segment,
        row_count_text=str(item.row_count),
        freshness_hours=str(item.freshness_hours),
        category_text=item.category,
        contact_email=item.contact_email,
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_snapshot_views(items: list[JoinPathSnapshot]) -> list[JoinPathSnapshotView]:
    views: list[JoinPathSnapshotView] = []
    for item in items:
        views.append(to_join_path_snapshot_view(item))
    return views


def sum_join_path_snapshot_view(view: JoinPathSnapshotView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_row_count = int(view.row_count_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_duration_minutes) + float(parsed_row_count) + float(parsed_freshness_hours)


@dataclass
class JoinPathSnapshotManager:
    """Moves join path snapshots through their life cycle and keeps a journal of what it did."""

    store: JoinPathSnapshotStore
    validator: JoinPathSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathSnapshotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathSnapshotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path snapshot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_join_path_snapshot_manager(store: JoinPathSnapshotStore, clock: Clock) -> JoinPathSnapshotManager:
    return JoinPathSnapshotManager(
        store=store,
        validator=default_join_path_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_snapshot_engine(),
    )


def merge_join_path_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def join_path_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
