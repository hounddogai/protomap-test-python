"""Batched consent snapshots: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedConsentSnapshotStatus(StrEnum):
    """Where a batched consent snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedConsentSnapshot:
    """One batched consent snapshot, with what the planners need to act on it."""

    code: str
    name: str
    unit: str
    owner_team: str
    ends_at: int
    cost: float
    limit: int
    status: BatchedConsentSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedConsentSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedConsentSnapshotStatus) -> bool:
        match self.status:
            case BatchedConsentSnapshotStatus.IDLE:
                match next_:
                    case BatchedConsentSnapshotStatus.READY | BatchedConsentSnapshotStatus.STOPPED:
                        return True
                return False
            case BatchedConsentSnapshotStatus.WARMING:
                return next_ == BatchedConsentSnapshotStatus.DRAINING
            case BatchedConsentSnapshotStatus.READY:
                return next_ == BatchedConsentSnapshotStatus.DRAINING or next_ == BatchedConsentSnapshotStatus.STOPPED
            case BatchedConsentSnapshotStatus.DRAINING:
                return next_ == BatchedConsentSnapshotStatus.STOPPED
        return False

    def move_to(self, next_: BatchedConsentSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched consent snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'batched consent snapshot'} {self.code}"

    def effective_total(self) -> float:
        return round(self.cost + float(self.limit), 2)

    def copy(self) -> BatchedConsentSnapshot:
        return BatchedConsentSnapshot(
            code=self.code,
            name=self.name,
            unit=self.unit,
            owner_team=self.owner_team,
            ends_at=self.ends_at,
            cost=self.cost,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_consent_snapshot(code: str, name: str) -> BatchedConsentSnapshot:
    """Starts a batched consent snapshot in status idle."""
    return BatchedConsentSnapshot(
        code=code,
        name=name,
        unit="",
        owner_team="",
        ends_at=0,
        cost=0.0,
        limit=0,
        status=BatchedConsentSnapshotStatus.IDLE,
    )


class BatchedConsentSnapshotRule(Protocol):
    """A rule a batched consent snapshot must pass. Check returns its problems, or none."""

    def check(self, item: BatchedConsentSnapshot) -> list[str]: ...


@dataclass
class BatchedConsentSnapshotEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedConsentSnapshot) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class BatchedConsentSnapshotOwnerTeamLengthRule:
    max_length: int

    def check(self, item: BatchedConsentSnapshot) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedConsentSnapshotRequiredUnitRule:
    message: str

    def check(self, item: BatchedConsentSnapshot) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedConsentSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: BatchedConsentSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedConsentSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: BatchedConsentSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedConsentSnapshotAllowedNameRule:
    allowed: list[str]

    def check(self, item: BatchedConsentSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class BatchedConsentSnapshotValidator:
    """Runs every rule of a batched consent snapshot."""

    rules: list[BatchedConsentSnapshotRule]

    def validate(self, item: BatchedConsentSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedConsentSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedConsentSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_consent_snapshot_validator() -> BatchedConsentSnapshotValidator:
    return BatchedConsentSnapshotValidator(
        rules=[BatchedConsentSnapshotEndsAtRangeRule(min=120, max=3600), BatchedConsentSnapshotOwnerTeamLengthRule(max_length=120), BatchedConsentSnapshotRequiredUnitRule(message="batched consent snapshot needs a value"), BatchedConsentSnapshotCodePrefixRule(prefix="OPS"), BatchedConsentSnapshotCodeLengthRule(max_length=255), BatchedConsentSnapshotAllowedNameRule(allowed=[])],
    )


class BatchedConsentSnapshotStore(Protocol):
    """Keeps batched consent snapshots by code."""

    def find(self, code: str) -> BatchedConsentSnapshot | None: ...

    def save(self, item: BatchedConsentSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedConsentSnapshot]: ...


@dataclass
class MemoryBatchedConsentSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedConsentSnapshot]
    order: list[str]

    def find(self, code: str) -> BatchedConsentSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedConsentSnapshot) -> None:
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

    def list(self) -> list[BatchedConsentSnapshot]:
        out: list[BatchedConsentSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_consent_snapshot_store() -> BatchedConsentSnapshotStore:
    return MemoryBatchedConsentSnapshotStore(items={}, order=[])


@dataclass
class CachedBatchedConsentSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedConsentSnapshotStore
    entries: dict[str, BatchedConsentSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedConsentSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedConsentSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedConsentSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedConsentSnapshot]:
        return self.inner.list()


def new_cached_batched_consent_snapshot_store(
    inner: MemoryBatchedConsentSnapshotStore,
    ttl: int,
    clock: Clock,
) -> BatchedConsentSnapshotStore:
    return CachedBatchedConsentSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedConsentSnapshotQuery:
    """Selects batched consent snapshots. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedConsentSnapshot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedConsentSnapshot]) -> list[BatchedConsentSnapshot]:
        matched: list[BatchedConsentSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_consent_snapshots(
    store: BatchedConsentSnapshotStore,
    query: BatchedConsentSnapshotQuery,
) -> list[BatchedConsentSnapshot]:
    return query.apply(store.list())


class BatchedConsentSnapshotModifier(Protocol):
    """One step of the batched consent snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedConsentSnapshot, value: float) -> float: ...


@dataclass
class FlaggedBatchedConsentSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedConsentSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedConsentSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedConsentSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedConsentSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedConsentSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitBatchedConsentSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: BatchedConsentSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedConsentSnapshotEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: BatchedConsentSnapshot, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentBatchedConsentSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedConsentSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedConsentSnapshotEngine:
    """Runs the batched consent snapshot steps in order and keeps a trace of each."""

    steps: list[BatchedConsentSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedConsentSnapshot) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedConsentSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_consent_snapshot_engine(flags: Registry) -> BatchedConsentSnapshotEngine:
    return BatchedConsentSnapshotEngine(
        steps=[FlaggedBatchedConsentSnapshotAdjuster(flags=flags, flag="batched-consent-snapshot-lenient", percent=6.5), MinimumBatchedConsentSnapshotAdjuster(minimum=28.8), RoundingBatchedConsentSnapshotAdjuster(step=1.0), UnitBatchedConsentSnapshotAdjuster(factors={"north": 0.8, "online": 0.79, "east": 0.87}), BatchedConsentSnapshotEndsAtOffsetAdjuster(weight=0.35), PercentBatchedConsentSnapshotAdjuster(percent=-5.0)],
        trace=[],
        floor=2.3,
        ceiling=39474.2,
    )


@dataclass
class BatchedConsentSnapshotView:
    """How screens and exports show a batched consent snapshot."""

    code_text: str
    name: str
    unit: str
    owner_team: str
    ends_at_text: str
    cost: str
    limit: str
    status_label: str


def to_batched_consent_snapshot_view(item: BatchedConsentSnapshot) -> BatchedConsentSnapshotView:
    return BatchedConsentSnapshotView(
        code_text=truncate(item.code, 64),
        name=item.name,
        unit=truncate(item.unit, 40),
        owner_team=item.owner_team,
        ends_at_text=str(item.ends_at),
        cost=format(item.cost, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_batched_consent_snapshot_views(items: list[BatchedConsentSnapshot]) -> list[BatchedConsentSnapshotView]:
    views: list[BatchedConsentSnapshotView] = []
    for item in items:
        views.append(to_batched_consent_snapshot_view(item))
    return views


def sum_batched_consent_snapshot_view(view: BatchedConsentSnapshotView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_cost = float(view.cost)
    parsed_limit = int(view.limit)
    return float(parsed_ends_at) + parsed_cost + float(parsed_limit)


@dataclass
class BatchedConsentSnapshotWorkflow:
    """Moves batched consent snapshots through their life cycle and keeps a journal of what it did."""

    store: BatchedConsentSnapshotStore
    validator: BatchedConsentSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: BatchedConsentSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched consent snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedConsentSnapshotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched consent snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedConsentSnapshotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched consent snapshot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_batched_consent_snapshot_workflow(
    store: BatchedConsentSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> BatchedConsentSnapshotWorkflow:
    return BatchedConsentSnapshotWorkflow(
        store=store,
        validator=default_batched_consent_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_consent_snapshot_engine(flags),
    )


def probe_batched_consent_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-consent-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_consent_snapshot_code(code: str) -> str:
    """Puts a batched consent snapshot code in its canonical BCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCS-"):
        return clean
    return f"BCS-{clean.replace(' ', '-')}"


def merge_batched_consent_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_consent_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
