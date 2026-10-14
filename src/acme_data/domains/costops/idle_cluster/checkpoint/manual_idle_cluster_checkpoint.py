"""Manual idle cluster checkpoints: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualIdleClusterCheckpointStatus(StrEnum):
    """Where a manual idle cluster checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualIdleClusterCheckpoint:
    """The record of a manual idle cluster checkpoint and its current status."""

    code: str
    title: str
    freshness_hours: int
    name: str
    segment: str
    attempts: int
    priority: int
    owner_id: str
    contact_email: str
    version: int
    status: ManualIdleClusterCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualIdleClusterCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualIdleClusterCheckpointStatus) -> bool:
        match self.status:
            case ManualIdleClusterCheckpointStatus.PROPOSED:
                match next_:
                    case ManualIdleClusterCheckpointStatus.APPROVED:
                        return True
                return False
            case ManualIdleClusterCheckpointStatus.APPROVED:
                return next_ == ManualIdleClusterCheckpointStatus.REJECTED
            case ManualIdleClusterCheckpointStatus.REJECTED:
                return next_ == ManualIdleClusterCheckpointStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualIdleClusterCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual idle cluster checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_volume(self) -> float:
        return round(float(self.version) + float(self.priority), 2)

    def copy(self) -> ManualIdleClusterCheckpoint:
        return ManualIdleClusterCheckpoint(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            name=self.name,
            segment=self.segment,
            attempts=self.attempts,
            priority=self.priority,
            owner_id=self.owner_id,
            contact_email=self.contact_email,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_idle_cluster_checkpoint(code: str, title: str) -> ManualIdleClusterCheckpoint:
    """Starts a manual idle cluster checkpoint in status proposed."""
    return ManualIdleClusterCheckpoint(
        code=code,
        title=title,
        freshness_hours=0,
        name="",
        segment="",
        attempts=0,
        priority=0,
        owner_id="",
        contact_email="",
        version=0,
        status=ManualIdleClusterCheckpointStatus.PROPOSED,
    )


class ManualIdleClusterCheckpointRule(Protocol):
    """A rule a manual idle cluster checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ManualIdleClusterCheckpoint) -> list[str]: ...


@dataclass
class ManualIdleClusterCheckpointAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: ManualIdleClusterCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is stale"]
        return []


@dataclass
class ManualIdleClusterCheckpointVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualIdleClusterCheckpoint) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ManualIdleClusterCheckpointRequiredNameRule:
    message: str

    def check(self, item: ManualIdleClusterCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIdleClusterCheckpointRequiredCodeRule:
    message: str

    def check(self, item: ManualIdleClusterCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIdleClusterCheckpointRequiredTitleRule:
    message: str

    def check(self, item: ManualIdleClusterCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIdleClusterCheckpointFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ManualIdleClusterCheckpoint) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ManualIdleClusterCheckpointValidator:
    """Runs every rule of a manual idle cluster checkpoint."""

    rules: list[ManualIdleClusterCheckpointRule]

    def validate(self, item: ManualIdleClusterCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualIdleClusterCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualIdleClusterCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_idle_cluster_checkpoint_validator() -> ManualIdleClusterCheckpointValidator:
    return ManualIdleClusterCheckpointValidator(
        rules=[ManualIdleClusterCheckpointAllowedOwnerIdRule(allowed=["pending"]), ManualIdleClusterCheckpointVersionRangeRule(min=16, max=255), ManualIdleClusterCheckpointRequiredNameRule(message="manual idle cluster checkpoint needs a value"), ManualIdleClusterCheckpointRequiredCodeRule(message="manual idle cluster checkpoint needs a value"), ManualIdleClusterCheckpointRequiredTitleRule(message="manual idle cluster checkpoint needs this field"), ManualIdleClusterCheckpointFreshnessHoursRangeRule(min=64, max=1000)],
    )


class ManualIdleClusterCheckpointStore(Protocol):
    """Keeps manual idle cluster checkpoints by code."""

    def find(self, code: str) -> ManualIdleClusterCheckpoint | None: ...

    def save(self, item: ManualIdleClusterCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualIdleClusterCheckpoint]: ...


@dataclass
class MemoryManualIdleClusterCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualIdleClusterCheckpoint]
    order: list[str]

    def find(self, code: str) -> ManualIdleClusterCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualIdleClusterCheckpoint) -> None:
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

    def list(self) -> list[ManualIdleClusterCheckpoint]:
        out: list[ManualIdleClusterCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_idle_cluster_checkpoint_store() -> ManualIdleClusterCheckpointStore:
    return MemoryManualIdleClusterCheckpointStore(items={}, order=[])


@dataclass
class CachedManualIdleClusterCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualIdleClusterCheckpointStore
    entries: dict[str, ManualIdleClusterCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualIdleClusterCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualIdleClusterCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualIdleClusterCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualIdleClusterCheckpoint]:
        return self.inner.list()


def new_cached_manual_idle_cluster_checkpoint_store(
    inner: MemoryManualIdleClusterCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ManualIdleClusterCheckpointStore:
    return CachedManualIdleClusterCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualIdleClusterCheckpointQuery:
    """Selects manual idle cluster checkpoints. Empty fields match all."""

    segment: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualIdleClusterCheckpoint) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualIdleClusterCheckpoint]) -> list[ManualIdleClusterCheckpoint]:
        matched: list[ManualIdleClusterCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_idle_cluster_checkpoints(
    store: ManualIdleClusterCheckpointStore,
    query: ManualIdleClusterCheckpointQuery,
) -> list[ManualIdleClusterCheckpoint]:
    return query.apply(store.list())


class ManualIdleClusterCheckpointAdjuster(Protocol):
    """One step of the manual idle cluster checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualIdleClusterCheckpoint, value: float) -> float: ...


@dataclass
class CapManualIdleClusterCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualIdleClusterCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentManualIdleClusterCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ManualIdleClusterCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualIdleClusterCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualIdleClusterCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualIdleClusterCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualIdleClusterCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualIdleClusterCheckpointEngine:
    """Runs the manual idle cluster checkpoint steps in order and keeps a trace of each."""

    steps: list[ManualIdleClusterCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualIdleClusterCheckpoint) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualIdleClusterCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_idle_cluster_checkpoint_engine() -> ManualIdleClusterCheckpointEngine:
    return ManualIdleClusterCheckpointEngine(
        steps=[CapManualIdleClusterCheckpointAdjuster(cap=2245.0), SegmentManualIdleClusterCheckpointAdjuster(factors={"central": 0.94, "south": 1.05}), RoundingManualIdleClusterCheckpointAdjuster(step=0.05), TieredManualIdleClusterCheckpointAdjuster(bounds=[1640.0, 4132.0, 7209.0, 7923.0], rates=[0.84, 0.85, 0.96, 1.17])],
        trace=[],
        floor=1.7,
        ceiling=99897.0,
    )


@dataclass
class ManualIdleClusterCheckpointManager:
    """Moves manual idle cluster checkpoints through their life cycle and keeps a journal of what it did."""

    store: ManualIdleClusterCheckpointStore
    validator: ManualIdleClusterCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: ManualIdleClusterCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual idle cluster checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualIdleClusterCheckpointStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual idle cluster checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualIdleClusterCheckpointStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual idle cluster checkpoint {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_idle_cluster_checkpoint_manager(
    store: ManualIdleClusterCheckpointStore,
    clock: Clock,
) -> ManualIdleClusterCheckpointManager:
    return ManualIdleClusterCheckpointManager(
        store=store,
        validator=default_manual_idle_cluster_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_idle_cluster_checkpoint_engine(),
    )


def probe_manual_idle_cluster_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-idle-cluster-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_idle_cluster_checkpoint_code(code: str) -> str:
    """Puts a manual idle cluster checkpoint code in its canonical MICC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MICC-"):
        return clean
    return f"MICC-{clean.replace(' ', '-')}"


def manual_idle_cluster_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
