"""Deployment entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DeploymentEntryStatus(StrEnum):
    """Where a deployment entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeploymentEntry:
    """One deployment entry, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    partition: str
    revision: int
    maximum: float
    bytes_scanned: int
    source: str
    budget: float
    status: DeploymentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeploymentEntryStatus) -> bool:
        match self.status:
            case DeploymentEntryStatus.REQUESTED:
                return next_ == DeploymentEntryStatus.REVOKED or next_ == DeploymentEntryStatus.EXPIRED
            case DeploymentEntryStatus.GRANTED:
                match next_:
                    case DeploymentEntryStatus.EXPIRED:
                        return True
                return False
            case DeploymentEntryStatus.REVOKED:
                match next_:
                    case DeploymentEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'deployment entry'} {self.code}"

    def projected_load(self) -> float:
        return round(self.maximum + self.budget, 2)

    def copy(self) -> DeploymentEntry:
        return DeploymentEntry(
            code=self.code,
            title=self.title,
            notes=self.notes,
            partition=self.partition,
            revision=self.revision,
            maximum=self.maximum,
            bytes_scanned=self.bytes_scanned,
            source=self.source,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_deployment_entry(code: str, title: str) -> DeploymentEntry:
    """Starts a deployment entry in status requested."""
    return DeploymentEntry(
        code=code,
        title=title,
        notes="",
        partition="",
        revision=0,
        maximum=0.0,
        bytes_scanned=0,
        source="",
        budget=0.0,
        status=DeploymentEntryStatus.REQUESTED,
    )


class DeploymentEntryRule(Protocol):
    """A rule a deployment entry must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentEntry) -> list[str]: ...


@dataclass
class DeploymentEntryMaximumRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentEntry) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentEntryRequiredPartitionRule:
    message: str

    def check(self, item: DeploymentEntry) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentEntryRequiredTitleRule:
    message: str

    def check(self, item: DeploymentEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentEntryNotesLengthRule:
    max_length: int

    def check(self, item: DeploymentEntry) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentEntryRevisionRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentEntry) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class DeploymentEntryTitleLengthRule:
    max_length: int

    def check(self, item: DeploymentEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentEntryValidator:
    """Runs every rule of a deployment entry."""

    rules: list[DeploymentEntryRule]

    def validate(self, item: DeploymentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_entry_validator() -> DeploymentEntryValidator:
    return DeploymentEntryValidator(
        rules=[DeploymentEntryMaximumRangeRule(min=2.2, max=4634.8), DeploymentEntryRequiredPartitionRule(message="deployment entry needs an entry"), DeploymentEntryRequiredTitleRule(message="deployment entry needs this field"), DeploymentEntryNotesLengthRule(max_length=3600), DeploymentEntryRevisionRangeRule(min=64, max=255), DeploymentEntryTitleLengthRule(max_length=16)],
    )


class DeploymentEntryStore(Protocol):
    """Keeps deployment entries by code."""

    def find(self, code: str) -> DeploymentEntry | None: ...

    def save(self, item: DeploymentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentEntry]: ...


@dataclass
class MemoryDeploymentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentEntry]
    order: list[str]

    def find(self, code: str) -> DeploymentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentEntry) -> None:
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

    def list(self) -> list[DeploymentEntry]:
        out: list[DeploymentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_entry_store() -> DeploymentEntryStore:
    return MemoryDeploymentEntryStore(items={}, order=[])


@dataclass
class CachedDeploymentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentEntryStore
    entries: dict[str, DeploymentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentEntry]:
        return self.inner.list()


def new_cached_deployment_entry_store(
    inner: MemoryDeploymentEntryStore,
    ttl: int,
    clock: Clock,
) -> DeploymentEntryStore:
    return CachedDeploymentEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentEntryQuery:
    """Selects deployment entries. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentEntry) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentEntry]) -> list[DeploymentEntry]:
        matched: list[DeploymentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_entries(store: DeploymentEntryStore, query: DeploymentEntryQuery) -> list[DeploymentEntry]:
    return query.apply(store.list())


class DeploymentEntryModifier(Protocol):
    """One step of the deployment entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentEntry, value: float) -> float: ...


@dataclass
class MinimumDeploymentEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDeploymentEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceDeploymentEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DeploymentEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDeploymentEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDeploymentEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDeploymentEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeploymentEntryEngine:
    """Runs the deployment entry steps in order and keeps a trace of each."""

    steps: list[DeploymentEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeploymentEntry) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[DeploymentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_deployment_entry_engine(flags: Registry) -> DeploymentEntryEngine:
    return DeploymentEntryEngine(
        steps=[MinimumDeploymentEntryAdjuster(minimum=44.8), PercentDeploymentEntryAdjuster(percent=-18.9), SourceDeploymentEntryAdjuster(factors={"online": 1.09, "east": 1.06, "central": 0.95}), CapDeploymentEntryAdjuster(cap=26240.0), FlaggedDeploymentEntryAdjuster(flags=flags, flag="deployment-entry-weighted", percent=5.7), RoundingDeploymentEntryAdjuster(step=0.05)],
        trace=[],
        floor=4.0,
        ceiling=74845.4,
    )


@dataclass
class DeploymentEntryCoordinator:
    """Moves deployment entries through their life cycle and keeps a journal of what it did."""

    store: DeploymentEntryStore
    validator: DeploymentEntryValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment entry {code} not found")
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


def new_deployment_entry_coordinator(
    store: DeploymentEntryStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentEntryCoordinator:
    return DeploymentEntryCoordinator(
        store=store,
        validator=default_deployment_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_entry_engine(flags),
    )


def merge_deployment_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def deployment_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32160.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32160.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_deployment_entry_code(code: str) -> str:
    """Puts a deployment entry code in its canonical DE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DE-"):
        return clean
    return f"DE-{clean.replace(' ', '-')}"


def deployment_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
