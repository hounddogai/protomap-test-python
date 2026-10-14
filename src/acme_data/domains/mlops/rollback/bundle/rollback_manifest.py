"""Rollback manifests: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollbackManifestStatus(StrEnum):
    """Where a rollback manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackManifest:
    """A rollback manifest as the rollback team keeps it."""

    code: str
    label: str
    weight: float
    notes: str
    timezone: str
    quantity: int
    active: bool
    watermark: int
    description: str
    sample_rate: float
    job_id: str
    status: RollbackManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackManifestStatus) -> bool:
        match self.status:
            case RollbackManifestStatus.PROPOSED:
                return next_ == RollbackManifestStatus.APPROVED or next_ == RollbackManifestStatus.WITHDRAWN
            case RollbackManifestStatus.APPROVED:
                match next_:
                    case RollbackManifestStatus.REJECTED | RollbackManifestStatus.WITHDRAWN:
                        return True
                return False
            case RollbackManifestStatus.REJECTED:
                match next_:
                    case RollbackManifestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_value(self) -> float:
        return round(self.sample_rate * float(self.quantity), 2)

    def copy(self) -> RollbackManifest:
        return RollbackManifest(
            code=self.code,
            label=self.label,
            weight=self.weight,
            notes=self.notes,
            timezone=self.timezone,
            quantity=self.quantity,
            active=self.active,
            watermark=self.watermark,
            description=self.description,
            sample_rate=self.sample_rate,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_manifest(code: str, label: str) -> RollbackManifest:
    """Starts a rollback manifest in status proposed."""
    return RollbackManifest(
        code=code,
        label=label,
        weight=0.0,
        notes="",
        timezone="",
        quantity=0,
        active=False,
        watermark=0,
        description="",
        sample_rate=0.0,
        job_id="",
        status=RollbackManifestStatus.PROPOSED,
    )


class RollbackManifestRule(Protocol):
    """A rule a rollback manifest must pass. Check returns its problems, or none."""

    def check(self, item: RollbackManifest) -> list[str]: ...


@dataclass
class RollbackManifestCodeLengthRule:
    max_length: int

    def check(self, item: RollbackManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackManifestRequiredTimezoneRule:
    message: str

    def check(self, item: RollbackManifest) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackManifestRequiredNotesRule:
    message: str

    def check(self, item: RollbackManifest) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackManifestValidator:
    """Runs every rule of a rollback manifest."""

    rules: list[RollbackManifestRule]

    def validate(self, item: RollbackManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_manifest_validator() -> RollbackManifestValidator:
    return RollbackManifestValidator(
        rules=[RollbackManifestCodeLengthRule(max_length=3600), RollbackManifestRequiredTimezoneRule(message="rollback manifest needs a value"), RollbackManifestRequiredNotesRule(message="rollback manifest needs a value")],
    )


class RollbackManifestStore(Protocol):
    """Keeps rollback manifests by code."""

    def find(self, code: str) -> RollbackManifest | None: ...

    def save(self, item: RollbackManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackManifest]: ...


@dataclass
class MemoryRollbackManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackManifest]
    order: list[str]

    def find(self, code: str) -> RollbackManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackManifest) -> None:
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

    def list(self) -> list[RollbackManifest]:
        out: list[RollbackManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_manifest_store() -> RollbackManifestStore:
    return MemoryRollbackManifestStore(items={}, order=[])


@dataclass
class CachedRollbackManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackManifestStore
    entries: dict[str, RollbackManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackManifest]:
        return self.inner.list()


def new_cached_rollback_manifest_store(
    inner: MemoryRollbackManifestStore,
    ttl: int,
    clock: Clock,
) -> RollbackManifestStore:
    return CachedRollbackManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackManifestQuery:
    """Selects rollback manifests. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackManifest]) -> list[RollbackManifest]:
        matched: list[RollbackManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_manifests(store: RollbackManifestStore, query: RollbackManifestQuery) -> list[RollbackManifest]:
    return query.apply(store.list())


class RollbackManifestAdjuster(Protocol):
    """One step of the rollback manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackManifest, value: float) -> float: ...


@dataclass
class FlaggedRollbackManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollbackManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollbackManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollbackManifestEngine:
    """Runs the rollback manifest steps in order and keeps a trace of each."""

    steps: list[RollbackManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollbackManifest) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rollback_manifest_engine(flags: Registry) -> RollbackManifestEngine:
    return RollbackManifestEngine(
        steps=[FlaggedRollbackManifestAdjuster(flags=flags, flag="rollback-manifest-seasonal", percent=5.5), PercentRollbackManifestAdjuster(percent=-5.8), TieredRollbackManifestAdjuster(bounds=[914.0, 2220.0, 3710.0], rates=[1.2, 1.18, 1.08])],
        trace=[],
        floor=1.4,
        ceiling=14520.5,
    )


def rollback_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rollback_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def rollback_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_rollback_manifest_code(code: str) -> str:
    """Puts a rollback manifest code in its canonical RM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RM-"):
        return clean
    return f"RM-{clean.replace(' ', '-')}"
