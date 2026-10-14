"""Incident checkpoints: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class IncidentCheckpointStatus(StrEnum):
    """Where a incident checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IncidentCheckpoint:
    """The record of a incident checkpoint and its current status."""

    code: str
    label: str
    batch_size: int
    name: str
    owner_id: str
    status: IncidentCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IncidentCheckpointStatus) -> bool:
        match self.status:
            case IncidentCheckpointStatus.IDLE:
                match next_:
                    case IncidentCheckpointStatus.READY:
                        return True
                return False
            case IncidentCheckpointStatus.WARMING:
                return next_ == IncidentCheckpointStatus.STOPPED
            case IncidentCheckpointStatus.READY:
                return next_ == IncidentCheckpointStatus.DRAINING or next_ == IncidentCheckpointStatus.STOPPED
            case IncidentCheckpointStatus.DRAINING:
                return next_ == IncidentCheckpointStatus.STOPPED
        return False

    def move_to(self, next_: IncidentCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'incident checkpoint'} {self.code}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> IncidentCheckpoint:
        return IncidentCheckpoint(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            name=self.name,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_incident_checkpoint(code: str, label: str) -> IncidentCheckpoint:
    """Starts a incident checkpoint in status idle."""
    return IncidentCheckpoint(
        code=code,
        label=label,
        batch_size=0,
        name="",
        owner_id="",
        status=IncidentCheckpointStatus.IDLE,
    )


class IncidentCheckpointRule(Protocol):
    """A rule a incident checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: IncidentCheckpoint) -> list[str]: ...


@dataclass
class IncidentCheckpointRequiredOwnerIdRule:
    message: str

    def check(self, item: IncidentCheckpoint) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: IncidentCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class IncidentCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: IncidentCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentCheckpointNameLengthRule:
    max_length: int

    def check(self, item: IncidentCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentCheckpointRequiredLabelRule:
    message: str

    def check(self, item: IncidentCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentCheckpointRequiredCodeRule:
    message: str

    def check(self, item: IncidentCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentCheckpointValidator:
    """Runs every rule of a incident checkpoint."""

    rules: list[IncidentCheckpointRule]

    def validate(self, item: IncidentCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_checkpoint_validator() -> IncidentCheckpointValidator:
    return IncidentCheckpointValidator(
        rules=[IncidentCheckpointRequiredOwnerIdRule(message="incident checkpoint needs this field"), IncidentCheckpointAllowedCodeRule(allowed=["adaptive"]), IncidentCheckpointCodePrefixRule(prefix="OPS"), IncidentCheckpointNameLengthRule(max_length=32), IncidentCheckpointRequiredLabelRule(message="incident checkpoint needs an entry"), IncidentCheckpointRequiredCodeRule(message="incident checkpoint needs an entry")],
    )


class IncidentCheckpointStore(Protocol):
    """Keeps incident checkpoints by code."""

    def find(self, code: str) -> IncidentCheckpoint | None: ...

    def save(self, item: IncidentCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentCheckpoint]: ...


@dataclass
class MemoryIncidentCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentCheckpoint]
    order: list[str]

    def find(self, code: str) -> IncidentCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentCheckpoint) -> None:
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

    def list(self) -> list[IncidentCheckpoint]:
        out: list[IncidentCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_checkpoint_store() -> IncidentCheckpointStore:
    return MemoryIncidentCheckpointStore(items={}, order=[])


@dataclass
class CachedIncidentCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentCheckpointStore
    entries: dict[str, IncidentCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentCheckpoint]:
        return self.inner.list()


def new_cached_incident_checkpoint_store(
    inner: MemoryIncidentCheckpointStore,
    ttl: int,
    clock: Clock,
) -> IncidentCheckpointStore:
    return CachedIncidentCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IncidentCheckpointQuery:
    """Selects incident checkpoints. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentCheckpoint]) -> list[IncidentCheckpoint]:
        matched: list[IncidentCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_checkpoints(
    store: IncidentCheckpointStore,
    query: IncidentCheckpointQuery,
) -> list[IncidentCheckpoint]:
    return query.apply(store.list())


class IncidentCheckpointAdjuster(Protocol):
    """One step of the incident checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentCheckpoint, value: float) -> float: ...


@dataclass
class LabelIncidentCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: IncidentCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingIncidentCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumIncidentCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentIncidentCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedIncidentCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentCheckpointEngine:
    """Runs the incident checkpoint steps in order and keeps a trace of each."""

    steps: list[IncidentCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IncidentCheckpoint) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_incident_checkpoint_engine(flags: Registry) -> IncidentCheckpointEngine:
    return IncidentCheckpointEngine(
        steps=[LabelIncidentCheckpointAdjuster(factors={"north": 1.1, "online": 1.05}), RoundingIncidentCheckpointAdjuster(step=0.05), MinimumIncidentCheckpointAdjuster(minimum=39.5), PercentIncidentCheckpointAdjuster(percent=-19.9), FlaggedIncidentCheckpointAdjuster(flags=flags, flag="incident-checkpoint-primary", percent=0.1)],
        trace=[],
        floor=0.2,
        ceiling=64530.5,
    )


@dataclass
class IncidentCheckpointView:
    """How screens and exports show a incident checkpoint."""

    code_text: str
    label: str
    batch_size: str
    name: str
    owner_id: str
    status_label: str


def to_incident_checkpoint_view(item: IncidentCheckpoint) -> IncidentCheckpointView:
    return IncidentCheckpointView(
        code_text=item.code,
        label=truncate(item.label, 64),
        batch_size=str(item.batch_size),
        name=item.name,
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_incident_checkpoint_views(items: list[IncidentCheckpoint]) -> list[IncidentCheckpointView]:
    views: list[IncidentCheckpointView] = []
    for item in items:
        views.append(to_incident_checkpoint_view(item))
    return views


def sum_incident_checkpoint_view(view: IncidentCheckpointView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


@dataclass
class IncidentCheckpointWorkflow:
    """Moves incident checkpoints through their life cycle and keeps a journal of what it did."""

    store: IncidentCheckpointStore
    validator: IncidentCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: IncidentCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentCheckpointStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentCheckpointStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident checkpoint {code} not found")
        result = self.engine.evaluate(item)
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


def new_incident_checkpoint_workflow(
    store: IncidentCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> IncidentCheckpointWorkflow:
    return IncidentCheckpointWorkflow(
        store=store,
        validator=default_incident_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_checkpoint_engine(flags),
    )


def classify_incident_checkpoint(score: float) -> str:
    """Names the band a incident checkpoint score falls in."""
    if score < 31.3:
        return "high"
    if score < 34.8:
        return "ok"
    return "medium"


def incident_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def incident_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def incident_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84815.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84815.0:
            break
        spent += amount
        accepted += 1
    return accepted
