"""Global check run checkpoints: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalCheckRunCheckpointStatus(StrEnum):
    """Where a global check run checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalCheckRunCheckpoint:
    """The record of a global check run checkpoint and its current status."""

    code: str
    name: str
    job_id: str
    accuracy: float
    region: str
    summary: str
    status: GlobalCheckRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCheckRunCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalCheckRunCheckpointStatus) -> bool:
        match self.status:
            case GlobalCheckRunCheckpointStatus.IDLE:
                match next_:
                    case GlobalCheckRunCheckpointStatus.WARMING:
                        return True
                return False
            case GlobalCheckRunCheckpointStatus.WARMING:
                match next_:
                    case GlobalCheckRunCheckpointStatus.READY:
                        return True
                return False
            case GlobalCheckRunCheckpointStatus.READY:
                match next_:
                    case GlobalCheckRunCheckpointStatus.DRAINING | GlobalCheckRunCheckpointStatus.STOPPED:
                        return True
                return False
            case GlobalCheckRunCheckpointStatus.DRAINING:
                return next_ == GlobalCheckRunCheckpointStatus.STOPPED
        return False

    def move_to(self, next_: GlobalCheckRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global check run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> GlobalCheckRunCheckpoint:
        return GlobalCheckRunCheckpoint(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            accuracy=self.accuracy,
            region=self.region,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_check_run_checkpoint(code: str, name: str) -> GlobalCheckRunCheckpoint:
    """Starts a global check run checkpoint in status idle."""
    return GlobalCheckRunCheckpoint(
        code=code,
        name=name,
        job_id="",
        accuracy=0.0,
        region="",
        summary="",
        status=GlobalCheckRunCheckpointStatus.IDLE,
    )


class GlobalCheckRunCheckpointRule(Protocol):
    """A rule a global check run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCheckRunCheckpoint) -> list[str]: ...


@dataclass
class GlobalCheckRunCheckpointRequiredCodeRule:
    message: str

    def check(self, item: GlobalCheckRunCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCheckRunCheckpointRequiredNameRule:
    message: str

    def check(self, item: GlobalCheckRunCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCheckRunCheckpointRequiredJobIdRule:
    message: str

    def check(self, item: GlobalCheckRunCheckpoint) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCheckRunCheckpointValidator:
    """Runs every rule of a global check run checkpoint."""

    rules: list[GlobalCheckRunCheckpointRule]

    def validate(self, item: GlobalCheckRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCheckRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCheckRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_check_run_checkpoint_validator() -> GlobalCheckRunCheckpointValidator:
    return GlobalCheckRunCheckpointValidator(
        rules=[GlobalCheckRunCheckpointRequiredCodeRule(message="global check run checkpoint needs this field"), GlobalCheckRunCheckpointRequiredNameRule(message="global check run checkpoint needs an entry"), GlobalCheckRunCheckpointRequiredJobIdRule(message="global check run checkpoint needs an entry")],
    )


class GlobalCheckRunCheckpointStore(Protocol):
    """Keeps global check run checkpoints by code."""

    def find(self, code: str) -> GlobalCheckRunCheckpoint | None: ...

    def save(self, item: GlobalCheckRunCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCheckRunCheckpoint]: ...


@dataclass
class MemoryGlobalCheckRunCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCheckRunCheckpoint]
    order: list[str]

    def find(self, code: str) -> GlobalCheckRunCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCheckRunCheckpoint) -> None:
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

    def list(self) -> list[GlobalCheckRunCheckpoint]:
        out: list[GlobalCheckRunCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_check_run_checkpoint_store() -> GlobalCheckRunCheckpointStore:
    return MemoryGlobalCheckRunCheckpointStore(items={}, order=[])


@dataclass
class CachedGlobalCheckRunCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCheckRunCheckpointStore
    entries: dict[str, GlobalCheckRunCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCheckRunCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCheckRunCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCheckRunCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCheckRunCheckpoint]:
        return self.inner.list()


def new_cached_global_check_run_checkpoint_store(
    inner: MemoryGlobalCheckRunCheckpointStore,
    ttl: int,
    clock: Clock,
) -> GlobalCheckRunCheckpointStore:
    return CachedGlobalCheckRunCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCheckRunCheckpointQuery:
    """Selects global check run checkpoints. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCheckRunCheckpoint) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCheckRunCheckpoint]) -> list[GlobalCheckRunCheckpoint]:
        matched: list[GlobalCheckRunCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_check_run_checkpoints(
    store: GlobalCheckRunCheckpointStore,
    query: GlobalCheckRunCheckpointQuery,
) -> list[GlobalCheckRunCheckpoint]:
    return query.apply(store.list())


class GlobalCheckRunCheckpointModifier(Protocol):
    """One step of the global check run checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCheckRunCheckpoint, value: float) -> float: ...


@dataclass
class RegionGlobalCheckRunCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: GlobalCheckRunCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalCheckRunCheckpointAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: GlobalCheckRunCheckpoint, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class FlaggedGlobalCheckRunCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCheckRunCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlobalCheckRunCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCheckRunCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalCheckRunCheckpointEngine:
    """Runs the global check run checkpoint steps in order and keeps a trace of each."""

    steps: list[GlobalCheckRunCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalCheckRunCheckpoint) -> float:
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

    def evaluate_all(self, items: list[GlobalCheckRunCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_check_run_checkpoint_engine(flags: Registry) -> GlobalCheckRunCheckpointEngine:
    return GlobalCheckRunCheckpointEngine(
        steps=[RegionGlobalCheckRunCheckpointAdjuster(factors={"north": 0.72, "central": 1.31}), GlobalCheckRunCheckpointAccuracyOffsetAdjuster(weight=1.52), FlaggedGlobalCheckRunCheckpointAdjuster(flags=flags, flag="global-check-run-checkpoint-weighted", percent=2.5), PercentGlobalCheckRunCheckpointAdjuster(percent=16.0)],
        trace=[],
        floor=4.0,
        ceiling=8470.9,
    )


@dataclass
class GlobalCheckRunCheckpointView:
    """How screens and exports show a global check run checkpoint."""

    code_text: str
    name: str
    job_id_text: str
    accuracy_text: str
    region: str
    summary: str
    status_label: str


def to_global_check_run_checkpoint_view(item: GlobalCheckRunCheckpoint) -> GlobalCheckRunCheckpointView:
    return GlobalCheckRunCheckpointView(
        code_text=item.code,
        name=item.name,
        job_id_text=item.job_id,
        accuracy_text=format(item.accuracy, ".2f"),
        region=truncate(item.region, 64),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_global_check_run_checkpoint_views(
    items: list[GlobalCheckRunCheckpoint],
) -> list[GlobalCheckRunCheckpointView]:
    views: list[GlobalCheckRunCheckpointView] = []
    for item in items:
        views.append(to_global_check_run_checkpoint_view(item))
    return views


def sum_global_check_run_checkpoint_view(view: GlobalCheckRunCheckpointView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    return parsed_accuracy


@dataclass
class GlobalCheckRunCheckpointCoordinator:
    """Moves global check run checkpoints through their life cycle and keeps a journal of what it did."""

    store: GlobalCheckRunCheckpointStore
    validator: GlobalCheckRunCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: GlobalCheckRunCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global check run checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalCheckRunCheckpointStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global check run checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalCheckRunCheckpointStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global check run checkpoint {code} not found")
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


def new_global_check_run_checkpoint_coordinator(
    store: GlobalCheckRunCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> GlobalCheckRunCheckpointCoordinator:
    return GlobalCheckRunCheckpointCoordinator(
        store=store,
        validator=default_global_check_run_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_global_check_run_checkpoint_engine(flags),
    )


def merge_global_check_run_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_global_check_run_checkpoint_code(code: str) -> str:
    """Puts a global check run checkpoint code in its canonical GCRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCRC-"):
        return clean
    return f"GCRC-{clean.replace(' ', '-')}"


def probe_global_check_run_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-check-run-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
