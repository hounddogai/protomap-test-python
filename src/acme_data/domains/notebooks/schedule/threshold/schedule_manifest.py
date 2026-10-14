"""Schedule manifests: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class ScheduleManifestStatus(StrEnum):
    """Where a schedule manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduleManifest:
    """The record of a schedule manifest and its current status."""

    code: str
    title: str
    checksum: str
    archived: bool
    amount: float
    ratio: float
    accuracy: float
    owner_id: str
    grace_days: int
    owner_team: str
    source: str
    status: ScheduleManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduleManifestStatus) -> bool:
        match self.status:
            case ScheduleManifestStatus.PLANNED:
                return next_ == ScheduleManifestStatus.SCHEDULED or next_ == ScheduleManifestStatus.COMPLETED
            case ScheduleManifestStatus.SCHEDULED:
                match next_:
                    case ScheduleManifestStatus.COMPLETED:
                        return True
                return False
            case ScheduleManifestStatus.IN_PROGRESS:
                return next_ == ScheduleManifestStatus.COMPLETED or next_ == ScheduleManifestStatus.CANCELLED
            case ScheduleManifestStatus.COMPLETED:
                match next_:
                    case ScheduleManifestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(self.ratio + self.amount, 2)

    def copy(self) -> ScheduleManifest:
        return ScheduleManifest(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            archived=self.archived,
            amount=self.amount,
            ratio=self.ratio,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            grace_days=self.grace_days,
            owner_team=self.owner_team,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_schedule_manifest(code: str, title: str) -> ScheduleManifest:
    """Starts a schedule manifest in status planned."""
    return ScheduleManifest(
        code=code,
        title=title,
        checksum="",
        archived=False,
        amount=0.0,
        ratio=0.0,
        accuracy=0.0,
        owner_id="",
        grace_days=0,
        owner_team="",
        source="",
        status=ScheduleManifestStatus.PLANNED,
    )


class ScheduleManifestRule(Protocol):
    """A rule a schedule manifest must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleManifest) -> list[str]: ...


@dataclass
class ScheduleManifestRequiredChecksumRule:
    message: str

    def check(self, item: ScheduleManifest) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleManifestOwnerIdLengthRule:
    max_length: int

    def check(self, item: ScheduleManifest) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleManifestAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: ScheduleManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is stale"]
        return []


@dataclass
class ScheduleManifestCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleManifestRequiredCodeRule:
    message: str

    def check(self, item: ScheduleManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleManifestChecksumLengthRule:
    max_length: int

    def check(self, item: ScheduleManifest) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleManifestValidator:
    """Runs every rule of a schedule manifest."""

    rules: list[ScheduleManifestRule]

    def validate(self, item: ScheduleManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_manifest_validator() -> ScheduleManifestValidator:
    return ScheduleManifestValidator(
        rules=[ScheduleManifestRequiredChecksumRule(message="schedule manifest needs an entry"), ScheduleManifestOwnerIdLengthRule(max_length=16), ScheduleManifestAllowedOwnerTeamRule(allowed=["seasonal"]), ScheduleManifestCodePrefixRule(prefix="REF"), ScheduleManifestRequiredCodeRule(message="schedule manifest needs an entry"), ScheduleManifestChecksumLengthRule(max_length=32)],
    )


class ScheduleManifestStore(Protocol):
    """Keeps schedule manifests by code."""

    def find(self, code: str) -> ScheduleManifest | None: ...

    def save(self, item: ScheduleManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleManifest]: ...


@dataclass
class MemoryScheduleManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleManifest]
    order: list[str]

    def find(self, code: str) -> ScheduleManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleManifest) -> None:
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

    def list(self) -> list[ScheduleManifest]:
        out: list[ScheduleManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_manifest_store() -> ScheduleManifestStore:
    return MemoryScheduleManifestStore(items={}, order=[])


@dataclass
class CachedScheduleManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleManifestStore
    entries: dict[str, ScheduleManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleManifest]:
        return self.inner.list()


def new_cached_schedule_manifest_store(
    inner: MemoryScheduleManifestStore,
    ttl: int,
    clock: Clock,
) -> ScheduleManifestStore:
    return CachedScheduleManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleManifestQuery:
    """Selects schedule manifests. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleManifest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleManifest]) -> list[ScheduleManifest]:
        matched: list[ScheduleManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_manifests(store: ScheduleManifestStore, query: ScheduleManifestQuery) -> list[ScheduleManifest]:
    return query.apply(store.list())


class ScheduleManifestAdjuster(Protocol):
    """One step of the schedule manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleManifest, value: float) -> float: ...


@dataclass
class TieredScheduleManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedScheduleManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduleManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduleManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduleManifestAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: ScheduleManifest, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CapScheduleManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduleManifestEngine:
    """Runs the schedule manifest steps in order and keeps a trace of each."""

    steps: list[ScheduleManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduleManifest) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_schedule_manifest_engine(flags: Registry) -> ScheduleManifestEngine:
    return ScheduleManifestEngine(
        steps=[TieredScheduleManifestAdjuster(bounds=[1717.0, 3307.0], rates=[0.83, 1.12]), FlaggedScheduleManifestAdjuster(flags=flags, flag="schedule-manifest-primary", percent=0.5), MinimumScheduleManifestAdjuster(minimum=48.5), PercentScheduleManifestAdjuster(percent=20.4), ScheduleManifestAmountOffsetAdjuster(weight=1.42), CapScheduleManifestAdjuster(cap=7155.0)],
        trace=[],
        floor=2.6,
        ceiling=13772.1,
    )


@dataclass
class ScheduleManifestWorkflow:
    """Moves schedule manifests through their life cycle and keeps a journal of what it did."""

    store: ScheduleManifestStore
    validator: ScheduleManifestValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleManifestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleManifestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule manifest {code} not found")
        result = self.engine.run(item)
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


def new_schedule_manifest_workflow(
    store: ScheduleManifestStore,
    clock: Clock,
    flags: Registry,
) -> ScheduleManifestWorkflow:
    return ScheduleManifestWorkflow(
        store=store,
        validator=default_schedule_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_manifest_engine(flags),
    )


def schedule_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7185.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7185.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_schedule_manifest(score: float) -> str:
    """Names the band a schedule manifest score falls in."""
    if score < 42.9:
        return "low"
    if score < 70.4:
        return "medium"
    if score < 73.8:
        return "watch"
    if score < 78.7:
        return "high"
    return "minimal"


def merge_schedule_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_schedule_manifest_code(code: str) -> str:
    """Puts a schedule manifest code in its canonical SM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SM-"):
        return clean
    return f"SM-{clean.replace(' ', '-')}"
