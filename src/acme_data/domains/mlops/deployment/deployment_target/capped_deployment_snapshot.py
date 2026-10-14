"""Capped deployment snapshots: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CappedDeploymentSnapshotStatus(StrEnum):
    """Where a capped deployment snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedDeploymentSnapshot:
    """The record of a capped deployment snapshot and its current status."""

    code: str
    title: str
    unit: str
    pinned: bool
    retries: int
    tags: list[str]
    status: CappedDeploymentSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDeploymentSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedDeploymentSnapshotStatus) -> bool:
        match self.status:
            case CappedDeploymentSnapshotStatus.NEW:
                match next_:
                    case CappedDeploymentSnapshotStatus.QUEUED:
                        return True
                return False
            case CappedDeploymentSnapshotStatus.QUEUED:
                return next_ == CappedDeploymentSnapshotStatus.RUNNING or next_ == CappedDeploymentSnapshotStatus.FAILED
            case CappedDeploymentSnapshotStatus.RUNNING:
                match next_:
                    case CappedDeploymentSnapshotStatus.DONE:
                        return True
                return False
            case CappedDeploymentSnapshotStatus.DONE:
                match next_:
                    case CappedDeploymentSnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedDeploymentSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped deployment snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped deployment snapshot'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> CappedDeploymentSnapshot:
        return CappedDeploymentSnapshot(
            code=self.code,
            title=self.title,
            unit=self.unit,
            pinned=self.pinned,
            retries=self.retries,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_deployment_snapshot(code: str, title: str) -> CappedDeploymentSnapshot:
    """Starts a capped deployment snapshot in status new."""
    return CappedDeploymentSnapshot(
        code=code,
        title=title,
        unit="",
        pinned=False,
        retries=0,
        tags=[],
        status=CappedDeploymentSnapshotStatus.NEW,
    )


class CappedDeploymentSnapshotRule(Protocol):
    """A rule a capped deployment snapshot must pass. Check returns its problems, or none."""

    def check(self, item: CappedDeploymentSnapshot) -> list[str]: ...


@dataclass
class CappedDeploymentSnapshotRequiredTitleRule:
    message: str

    def check(self, item: CappedDeploymentSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeploymentSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: CappedDeploymentSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDeploymentSnapshotRetriesRangeRule:
    min: int
    max: int

    def check(self, item: CappedDeploymentSnapshot) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class CappedDeploymentSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: CappedDeploymentSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDeploymentSnapshotValidator:
    """Runs every rule of a capped deployment snapshot."""

    rules: list[CappedDeploymentSnapshotRule]

    def validate(self, item: CappedDeploymentSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedDeploymentSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDeploymentSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_deployment_snapshot_validator() -> CappedDeploymentSnapshotValidator:
    return CappedDeploymentSnapshotValidator(
        rules=[CappedDeploymentSnapshotRequiredTitleRule(message="capped deployment snapshot needs an entry"), CappedDeploymentSnapshotTitleLengthRule(max_length=64), CappedDeploymentSnapshotRetriesRangeRule(min=32, max=3600), CappedDeploymentSnapshotCodeLengthRule(max_length=255)],
    )


class CappedDeploymentSnapshotStore(Protocol):
    """Keeps capped deployment snapshots by code."""

    def find(self, code: str) -> CappedDeploymentSnapshot | None: ...

    def save(self, item: CappedDeploymentSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDeploymentSnapshot]: ...


@dataclass
class MemoryCappedDeploymentSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDeploymentSnapshot]
    order: list[str]

    def find(self, code: str) -> CappedDeploymentSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDeploymentSnapshot) -> None:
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

    def list(self) -> list[CappedDeploymentSnapshot]:
        out: list[CappedDeploymentSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_deployment_snapshot_store() -> CappedDeploymentSnapshotStore:
    return MemoryCappedDeploymentSnapshotStore(items={}, order=[])


@dataclass
class CachedCappedDeploymentSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDeploymentSnapshotStore
    entries: dict[str, CappedDeploymentSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDeploymentSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDeploymentSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDeploymentSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDeploymentSnapshot]:
        return self.inner.list()


def new_cached_capped_deployment_snapshot_store(
    inner: MemoryCappedDeploymentSnapshotStore,
    ttl: int,
    clock: Clock,
) -> CappedDeploymentSnapshotStore:
    return CachedCappedDeploymentSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDeploymentSnapshotQuery:
    """Selects capped deployment snapshots. Empty fields match all."""

    unit: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDeploymentSnapshot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDeploymentSnapshot]) -> list[CappedDeploymentSnapshot]:
        matched: list[CappedDeploymentSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_deployment_snapshots(
    store: CappedDeploymentSnapshotStore,
    query: CappedDeploymentSnapshotQuery,
) -> list[CappedDeploymentSnapshot]:
    return query.apply(store.list())


class CappedDeploymentSnapshotModifier(Protocol):
    """One step of the capped deployment snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedDeploymentSnapshot, value: float) -> float: ...


@dataclass
class CappedDeploymentSnapshotRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: CappedDeploymentSnapshot, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedCappedDeploymentSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedDeploymentSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedDeploymentSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedDeploymentSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCappedDeploymentSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedDeploymentSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedDeploymentSnapshotEngine:
    """Runs the capped deployment snapshot steps in order and keeps a trace of each."""

    steps: list[CappedDeploymentSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedDeploymentSnapshot) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[CappedDeploymentSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_deployment_snapshot_engine(flags: Registry) -> CappedDeploymentSnapshotEngine:
    return CappedDeploymentSnapshotEngine(
        steps=[CappedDeploymentSnapshotRetriesOffsetAdjuster(weight=1.58), FlaggedCappedDeploymentSnapshotAdjuster(flags=flags, flag="capped-deployment-snapshot-regional", percent=-7.3), RoundingCappedDeploymentSnapshotAdjuster(step=0.05), PercentCappedDeploymentSnapshotAdjuster(percent=16.8)],
        trace=[],
        floor=3.0,
        ceiling=47005.1,
    )


@dataclass
class CappedDeploymentSnapshotView:
    """How screens and exports show a capped deployment snapshot."""

    code_text: str
    title: str
    unit: str
    pinned: str
    retries: str
    status_label: str


def to_capped_deployment_snapshot_view(item: CappedDeploymentSnapshot) -> CappedDeploymentSnapshotView:
    return CappedDeploymentSnapshotView(
        code_text=item.code,
        title=item.title,
        unit=item.unit,
        pinned=f"{item.pinned}",
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_capped_deployment_snapshot_views(
    items: list[CappedDeploymentSnapshot],
) -> list[CappedDeploymentSnapshotView]:
    views: list[CappedDeploymentSnapshotView] = []
    for item in items:
        views.append(to_capped_deployment_snapshot_view(item))
    return views


def sum_capped_deployment_snapshot_view(view: CappedDeploymentSnapshotView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


def classify_capped_deployment_snapshot(score: float) -> str:
    """Names the band a capped deployment snapshot score falls in."""
    if score < 33.6:
        return "watch"
    if score < 49.1:
        return "low"
    if score < 90.2:
        return "critical"
    return "ok"


def capped_deployment_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def capped_deployment_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
