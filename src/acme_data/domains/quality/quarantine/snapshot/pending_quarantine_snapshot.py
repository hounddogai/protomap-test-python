"""Pending quarantine snapshots: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.score.fallback_check_run_score import FallbackCheckRunScore
from acme_data.domains.quality.check_run.score.legacy_check_run_segment import classify_legacy_check_run_segment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingQuarantineSnapshotStatus(StrEnum):
    """Where a pending quarantine snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingQuarantineSnapshot:
    """The record of a pending quarantine snapshot and its current status."""

    code: str
    name: str
    accuracy: float
    capacity: int
    feature_name: str
    column: str
    summary: str
    status: PendingQuarantineSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQuarantineSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingQuarantineSnapshotStatus) -> bool:
        match self.status:
            case PendingQuarantineSnapshotStatus.CREATED:
                match next_:
                    case PendingQuarantineSnapshotStatus.PUBLISHED:
                        return True
                return False
            case PendingQuarantineSnapshotStatus.VALIDATED:
                return next_ == PendingQuarantineSnapshotStatus.PUBLISHED or next_ == PendingQuarantineSnapshotStatus.RETIRED
            case PendingQuarantineSnapshotStatus.PUBLISHED:
                return next_ == PendingQuarantineSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: PendingQuarantineSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending quarantine snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.capacity) * self.accuracy, 2)

    def copy(self) -> PendingQuarantineSnapshot:
        return PendingQuarantineSnapshot(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            capacity=self.capacity,
            feature_name=self.feature_name,
            column=self.column,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_quarantine_snapshot(code: str, name: str) -> PendingQuarantineSnapshot:
    """Starts a pending quarantine snapshot in status created."""
    return PendingQuarantineSnapshot(
        code=code,
        name=name,
        accuracy=0.0,
        capacity=0,
        feature_name="",
        column="",
        summary="",
        status=PendingQuarantineSnapshotStatus.CREATED,
    )


class PendingQuarantineSnapshotRule(Protocol):
    """A rule a pending quarantine snapshot must pass. Check returns its problems, or none."""

    def check(self, item: PendingQuarantineSnapshot) -> list[str]: ...


@dataclass
class PendingQuarantineSnapshotRequiredFeatureNameRule:
    message: str

    def check(self, item: PendingQuarantineSnapshot) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQuarantineSnapshotColumnLengthRule:
    max_length: int

    def check(self, item: PendingQuarantineSnapshot) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQuarantineSnapshotNameLengthRule:
    max_length: int

    def check(self, item: PendingQuarantineSnapshot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQuarantineSnapshotValidator:
    """Runs every rule of a pending quarantine snapshot."""

    rules: list[PendingQuarantineSnapshotRule]

    def validate(self, item: PendingQuarantineSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingQuarantineSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQuarantineSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_quarantine_snapshot_validator() -> PendingQuarantineSnapshotValidator:
    return PendingQuarantineSnapshotValidator(
        rules=[PendingQuarantineSnapshotRequiredFeatureNameRule(message="pending quarantine snapshot needs this field"), PendingQuarantineSnapshotColumnLengthRule(max_length=64), PendingQuarantineSnapshotNameLengthRule(max_length=32)],
    )


class PendingQuarantineSnapshotStore(Protocol):
    """Keeps pending quarantine snapshots by code."""

    def find(self, code: str) -> PendingQuarantineSnapshot | None: ...

    def save(self, item: PendingQuarantineSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQuarantineSnapshot]: ...


@dataclass
class MemoryPendingQuarantineSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQuarantineSnapshot]
    order: list[str]

    def find(self, code: str) -> PendingQuarantineSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQuarantineSnapshot) -> None:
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

    def list(self) -> list[PendingQuarantineSnapshot]:
        out: list[PendingQuarantineSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_quarantine_snapshot_store() -> PendingQuarantineSnapshotStore:
    return MemoryPendingQuarantineSnapshotStore(items={}, order=[])


@dataclass
class CachedPendingQuarantineSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQuarantineSnapshotStore
    entries: dict[str, PendingQuarantineSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQuarantineSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQuarantineSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQuarantineSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQuarantineSnapshot]:
        return self.inner.list()


def new_cached_pending_quarantine_snapshot_store(
    inner: MemoryPendingQuarantineSnapshotStore,
    ttl: int,
    clock: Clock,
) -> PendingQuarantineSnapshotStore:
    return CachedPendingQuarantineSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQuarantineSnapshotQuery:
    """Selects pending quarantine snapshots. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQuarantineSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQuarantineSnapshot]) -> list[PendingQuarantineSnapshot]:
        matched: list[PendingQuarantineSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_quarantine_snapshots(
    store: PendingQuarantineSnapshotStore,
    query: PendingQuarantineSnapshotQuery,
) -> list[PendingQuarantineSnapshot]:
    return query.apply(store.list())


class PendingQuarantineSnapshotStep(Protocol):
    """One step of the pending quarantine snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQuarantineSnapshot, value: float) -> float: ...


@dataclass
class TieredPendingQuarantineSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingQuarantineSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingQuarantineSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingQuarantineSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NamePendingQuarantineSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingQuarantineSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPendingQuarantineSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingQuarantineSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingQuarantineSnapshotAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: PendingQuarantineSnapshot, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class CapPendingQuarantineSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingQuarantineSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingQuarantineSnapshotEngine:
    """Runs the pending quarantine snapshot steps in order and keeps a trace of each."""

    steps: list[PendingQuarantineSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingQuarantineSnapshot) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[PendingQuarantineSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_quarantine_snapshot_engine() -> PendingQuarantineSnapshotEngine:
    return PendingQuarantineSnapshotEngine(
        steps=[TieredPendingQuarantineSnapshotAdjuster(bounds=[2148.0, 9641.0], rates=[1.03, 1.1]), MinimumPendingQuarantineSnapshotAdjuster(minimum=3.3), NamePendingQuarantineSnapshotAdjuster(factors={"north": 1.31, "south": 1.21, "online": 1.28}), RoundingPendingQuarantineSnapshotAdjuster(step=0.1), PendingQuarantineSnapshotAccuracyOffsetAdjuster(weight=1.65), CapPendingQuarantineSnapshotAdjuster(cap=14290.0)],
        trace=[],
        floor=1.6,
        ceiling=28625.4,
    )


@dataclass
class PendingQuarantineSnapshotView:
    """How screens and exports show a pending quarantine snapshot."""

    code: str
    name_text: str
    accuracy: str
    capacity: str
    feature_name: str
    column_text: str
    summary_text: str
    status_label: str


def to_pending_quarantine_snapshot_view(item: PendingQuarantineSnapshot) -> PendingQuarantineSnapshotView:
    return PendingQuarantineSnapshotView(
        code=item.code,
        name_text=item.name,
        accuracy=format(item.accuracy, ".2f"),
        capacity=str(item.capacity),
        feature_name=truncate(item.feature_name, 64),
        column_text=item.column,
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_pending_quarantine_snapshot_views(
    items: list[PendingQuarantineSnapshot],
) -> list[PendingQuarantineSnapshotView]:
    views: list[PendingQuarantineSnapshotView] = []
    for item in items:
        views.append(to_pending_quarantine_snapshot_view(item))
    return views


def sum_pending_quarantine_snapshot_view(view: PendingQuarantineSnapshotView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_capacity = int(view.capacity)
    return parsed_accuracy + float(parsed_capacity)


@dataclass
class PendingQuarantineSnapshotWorkflow:
    """Moves pending quarantine snapshots through their life cycle and keeps a journal of what it did."""

    store: PendingQuarantineSnapshotStore
    validator: PendingQuarantineSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: PendingQuarantineSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending quarantine snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQuarantineSnapshotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending quarantine snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQuarantineSnapshotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending quarantine snapshot {code} not found")
        result = self.engine.price(item)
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


def new_pending_quarantine_snapshot_workflow(
    store: PendingQuarantineSnapshotStore,
    clock: Clock,
) -> PendingQuarantineSnapshotWorkflow:
    return PendingQuarantineSnapshotWorkflow(
        store=store,
        validator=default_pending_quarantine_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_quarantine_snapshot_engine(),
    )


def classify_pending_quarantine_snapshot(score: float) -> str:
    """Names the band a pending quarantine snapshot score falls in."""
    if score < 16.9:
        return "medium"
    if score < 38.6:
        return "ok"
    if score < 44.1:
        return "elevated"
    if score < 67.1:
        return "minimal"
    return "critical"


def probe_pending_quarantine_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-quarantine-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_check_run_scores_for_snapshot(items: list[FallbackCheckRunScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_quarantine_snapshots_from_score(
    items: list[FallbackCheckRunScore],
) -> list[PendingQuarantineSnapshot]:
    out: list[PendingQuarantineSnapshot] = []
    for item in items:
        derived = new_pending_quarantine_snapshot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_pending_quarantine_snapshot(item: PendingQuarantineSnapshot) -> str:
    return classify_legacy_check_run_segment(item.net_exposure())
