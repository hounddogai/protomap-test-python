"""Strict retention snapshots: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class StrictRetentionSnapshotStatus(StrEnum):
    """Where a strict retention snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictRetentionSnapshot:
    """The record of a strict retention snapshot and its current status."""

    code: str
    title: str
    watermark: int
    attempts: int
    version: int
    status: StrictRetentionSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRetentionSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictRetentionSnapshotStatus) -> bool:
        match self.status:
            case StrictRetentionSnapshotStatus.OPEN:
                match next_:
                    case StrictRetentionSnapshotStatus.RESOLVED | StrictRetentionSnapshotStatus.ARCHIVED:
                        return True
                return False
            case StrictRetentionSnapshotStatus.IN_REVIEW:
                match next_:
                    case StrictRetentionSnapshotStatus.ARCHIVED:
                        return True
                return False
            case StrictRetentionSnapshotStatus.RESOLVED:
                match next_:
                    case StrictRetentionSnapshotStatus.REOPENED | StrictRetentionSnapshotStatus.ARCHIVED:
                        return True
                return False
            case StrictRetentionSnapshotStatus.REOPENED:
                return next_ == StrictRetentionSnapshotStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictRetentionSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict retention snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(float(self.version) - float(self.watermark), 2)

    def copy(self) -> StrictRetentionSnapshot:
        return StrictRetentionSnapshot(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            attempts=self.attempts,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_retention_snapshot(code: str, title: str) -> StrictRetentionSnapshot:
    """Starts a strict retention snapshot in status open."""
    return StrictRetentionSnapshot(
        code=code,
        title=title,
        watermark=0,
        attempts=0,
        version=0,
        status=StrictRetentionSnapshotStatus.OPEN,
    )


class StrictRetentionSnapshotRule(Protocol):
    """A rule a strict retention snapshot must pass. Check returns its problems, or none."""

    def check(self, item: StrictRetentionSnapshot) -> list[str]: ...


@dataclass
class StrictRetentionSnapshotWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: StrictRetentionSnapshot) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictRetentionSnapshotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictRetentionSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class StrictRetentionSnapshotAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: StrictRetentionSnapshot) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class StrictRetentionSnapshotVersionRangeRule:
    min: int
    max: int

    def check(self, item: StrictRetentionSnapshot) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class StrictRetentionSnapshotRequiredTitleRule:
    message: str

    def check(self, item: StrictRetentionSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRetentionSnapshotValidator:
    """Runs every rule of a strict retention snapshot."""

    rules: list[StrictRetentionSnapshotRule]

    def validate(self, item: StrictRetentionSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictRetentionSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictRetentionSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_retention_snapshot_validator() -> StrictRetentionSnapshotValidator:
    return StrictRetentionSnapshotValidator(
        rules=[StrictRetentionSnapshotWatermarkRangeRule(min=16, max=16), StrictRetentionSnapshotAllowedCodeRule(allowed=["fallback", "weighted", "tiered"]), StrictRetentionSnapshotAttemptsRangeRule(min=64, max=80), StrictRetentionSnapshotVersionRangeRule(min=64, max=3600), StrictRetentionSnapshotRequiredTitleRule(message="strict retention snapshot needs an entry")],
    )


class StrictRetentionSnapshotStore(Protocol):
    """Keeps strict retention snapshots by code."""

    def find(self, code: str) -> StrictRetentionSnapshot | None: ...

    def save(self, item: StrictRetentionSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictRetentionSnapshot]: ...


@dataclass
class MemoryStrictRetentionSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictRetentionSnapshot]
    order: list[str]

    def find(self, code: str) -> StrictRetentionSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictRetentionSnapshot) -> None:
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

    def list(self) -> list[StrictRetentionSnapshot]:
        out: list[StrictRetentionSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_retention_snapshot_store() -> StrictRetentionSnapshotStore:
    return MemoryStrictRetentionSnapshotStore(items={}, order=[])


@dataclass
class CachedStrictRetentionSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictRetentionSnapshotStore
    entries: dict[str, StrictRetentionSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictRetentionSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictRetentionSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictRetentionSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictRetentionSnapshot]:
        return self.inner.list()


def new_cached_strict_retention_snapshot_store(
    inner: MemoryStrictRetentionSnapshotStore,
    ttl: int,
    clock: Clock,
) -> StrictRetentionSnapshotStore:
    return CachedStrictRetentionSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictRetentionSnapshotQuery:
    """Selects strict retention snapshots. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictRetentionSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictRetentionSnapshot]) -> list[StrictRetentionSnapshot]:
        matched: list[StrictRetentionSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_retention_snapshots(
    store: StrictRetentionSnapshotStore,
    query: StrictRetentionSnapshotQuery,
) -> list[StrictRetentionSnapshot]:
    return query.apply(store.list())


class StrictRetentionSnapshotAdjuster(Protocol):
    """One step of the strict retention snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictRetentionSnapshot, value: float) -> float: ...


@dataclass
class PercentStrictRetentionSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictRetentionSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictRetentionSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictRetentionSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictRetentionSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictRetentionSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleStrictRetentionSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictRetentionSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictRetentionSnapshotAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: StrictRetentionSnapshot, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class RoundingStrictRetentionSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictRetentionSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictRetentionSnapshotEngine:
    """Runs the strict retention snapshot steps in order and keeps a trace of each."""

    steps: list[StrictRetentionSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictRetentionSnapshot) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[StrictRetentionSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_retention_snapshot_engine(flags: Registry) -> StrictRetentionSnapshotEngine:
    return StrictRetentionSnapshotEngine(
        steps=[PercentStrictRetentionSnapshotAdjuster(percent=12.8), FlaggedStrictRetentionSnapshotAdjuster(flags=flags, flag="strict-retention-snapshot-pending", percent=-3.6), CapStrictRetentionSnapshotAdjuster(cap=35932.0), TitleStrictRetentionSnapshotAdjuster(factors={"west": 1.27}), StrictRetentionSnapshotAttemptsOffsetAdjuster(weight=1.51), RoundingStrictRetentionSnapshotAdjuster(step=0.5)],
        trace=[],
        floor=0.4,
        ceiling=95755.8,
    )


@dataclass
class StrictRetentionSnapshotView:
    """How screens and exports show a strict retention snapshot."""

    code: str
    title: str
    watermark_text: str
    attempts: str
    version_text: str
    status_label: str


def to_strict_retention_snapshot_view(item: StrictRetentionSnapshot) -> StrictRetentionSnapshotView:
    return StrictRetentionSnapshotView(
        code=item.code,
        title=item.title,
        watermark_text=str(item.watermark),
        attempts=str(item.attempts),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_strict_retention_snapshot_views(items: list[StrictRetentionSnapshot]) -> list[StrictRetentionSnapshotView]:
    views: list[StrictRetentionSnapshotView] = []
    for item in items:
        views.append(to_strict_retention_snapshot_view(item))
    return views


def sum_strict_retention_snapshot_view(view: StrictRetentionSnapshotView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_attempts = int(view.attempts)
    parsed_version = int(view.version_text)
    return float(parsed_watermark) + float(parsed_attempts) + float(parsed_version)


@dataclass
class StrictRetentionSnapshotCoordinator:
    """Moves strict retention snapshots through their life cycle and keeps a journal of what it did."""

    store: StrictRetentionSnapshotStore
    validator: StrictRetentionSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: StrictRetentionSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict retention snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictRetentionSnapshotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict retention snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictRetentionSnapshotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict retention snapshot {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_strict_retention_snapshot_coordinator(
    store: StrictRetentionSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> StrictRetentionSnapshotCoordinator:
    return StrictRetentionSnapshotCoordinator(
        store=store,
        validator=default_strict_retention_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_retention_snapshot_engine(flags),
    )


def strict_retention_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def strict_retention_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
