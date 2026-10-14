"""Experiment manifests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExperimentManifestStatus(StrEnum):
    """Where a experiment manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExperimentManifest:
    """One experiment manifest, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    limit: int
    owner_team: str
    status: ExperimentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExperimentManifestStatus) -> bool:
        match self.status:
            case ExperimentManifestStatus.IDLE:
                match next_:
                    case ExperimentManifestStatus.WARMING:
                        return True
                return False
            case ExperimentManifestStatus.WARMING:
                match next_:
                    case ExperimentManifestStatus.READY | ExperimentManifestStatus.DRAINING:
                        return True
                return False
            case ExperimentManifestStatus.READY:
                match next_:
                    case ExperimentManifestStatus.DRAINING | ExperimentManifestStatus.STOPPED:
                        return True
                return False
            case ExperimentManifestStatus.DRAINING:
                return next_ == ExperimentManifestStatus.STOPPED
        return False

    def move_to(self, next_: ExperimentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(float(self.version) + float(self.limit), 2)

    def copy(self) -> ExperimentManifest:
        return ExperimentManifest(
            code=self.code,
            name=self.name,
            version=self.version,
            limit=self.limit,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_experiment_manifest(code: str, name: str) -> ExperimentManifest:
    """Starts a experiment manifest in status idle."""
    return ExperimentManifest(
        code=code,
        name=name,
        version=0,
        limit=0,
        owner_team="",
        status=ExperimentManifestStatus.IDLE,
    )


class ExperimentManifestRule(Protocol):
    """A rule a experiment manifest must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentManifest) -> list[str]: ...


@dataclass
class ExperimentManifestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ExperimentManifest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentManifestNameLengthRule:
    max_length: int

    def check(self, item: ExperimentManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentManifestRequiredCodeRule:
    message: str

    def check(self, item: ExperimentManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentManifestValidator:
    """Runs every rule of a experiment manifest."""

    rules: list[ExperimentManifestRule]

    def validate(self, item: ExperimentManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_manifest_validator() -> ExperimentManifestValidator:
    return ExperimentManifestValidator(
        rules=[ExperimentManifestOwnerTeamLengthRule(max_length=3600), ExperimentManifestNameLengthRule(max_length=255), ExperimentManifestRequiredCodeRule(message="experiment manifest needs an entry")],
    )


class ExperimentManifestStore(Protocol):
    """Keeps experiment manifests by code."""

    def find(self, code: str) -> ExperimentManifest | None: ...

    def save(self, item: ExperimentManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentManifest]: ...


@dataclass
class MemoryExperimentManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentManifest]
    order: list[str]

    def find(self, code: str) -> ExperimentManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentManifest) -> None:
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

    def list(self) -> list[ExperimentManifest]:
        out: list[ExperimentManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_manifest_store() -> ExperimentManifestStore:
    return MemoryExperimentManifestStore(items={}, order=[])


@dataclass
class CachedExperimentManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentManifestStore
    entries: dict[str, ExperimentManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentManifest]:
        return self.inner.list()


def new_cached_experiment_manifest_store(
    inner: MemoryExperimentManifestStore,
    ttl: int,
    clock: Clock,
) -> ExperimentManifestStore:
    return CachedExperimentManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentManifestQuery:
    """Selects experiment manifests. Empty fields match all."""

    owner_team: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentManifest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentManifest]) -> list[ExperimentManifest]:
        matched: list[ExperimentManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_manifests(
    store: ExperimentManifestStore,
    query: ExperimentManifestQuery,
) -> list[ExperimentManifest]:
    return query.apply(store.list())


class ExperimentManifestStep(Protocol):
    """One step of the experiment manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentManifest, value: float) -> float: ...


@dataclass
class TieredExperimentManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExperimentManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExperimentManifestLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: ExperimentManifest, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class RoundingExperimentManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumExperimentManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExperimentManifestEngine:
    """Runs the experiment manifest steps in order and keeps a trace of each."""

    steps: list[ExperimentManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExperimentManifest) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[ExperimentManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_experiment_manifest_engine() -> ExperimentManifestEngine:
    return ExperimentManifestEngine(
        steps=[TieredExperimentManifestAdjuster(bounds=[2113.0, 2278.0, 5303.0], rates=[0.91, 1.19, 0.92]), CapExperimentManifestAdjuster(cap=3768.0), ExperimentManifestLimitOffsetAdjuster(weight=0.08), RoundingExperimentManifestAdjuster(step=0.25), MinimumExperimentManifestAdjuster(minimum=35.5)],
        trace=[],
        floor=0.1,
        ceiling=94096.6,
    )


@dataclass
class ExperimentManifestView:
    """How screens and exports show a experiment manifest."""

    code: str
    name: str
    version: str
    limit: str
    owner_team_text: str
    status_label: str


def to_experiment_manifest_view(item: ExperimentManifest) -> ExperimentManifestView:
    return ExperimentManifestView(
        code=truncate(item.code, 120),
        name=item.name,
        version=str(item.version),
        limit=str(item.limit),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_experiment_manifest_views(items: list[ExperimentManifest]) -> list[ExperimentManifestView]:
    views: list[ExperimentManifestView] = []
    for item in items:
        views.append(to_experiment_manifest_view(item))
    return views


def sum_experiment_manifest_view(view: ExperimentManifestView) -> float:
    parsed_version = int(view.version)
    parsed_limit = int(view.limit)
    return float(parsed_version) + float(parsed_limit)


@dataclass
class ExperimentManifestManager:
    """Moves experiment manifests through their life cycle and keeps a journal of what it did."""

    store: ExperimentManifestStore
    validator: ExperimentManifestValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentManifestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentManifestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment manifest {code} not found")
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


def new_experiment_manifest_manager(store: ExperimentManifestStore, clock: Clock) -> ExperimentManifestManager:
    return ExperimentManifestManager(
        store=store,
        validator=default_experiment_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_manifest_engine(),
    )


def experiment_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_experiment_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
