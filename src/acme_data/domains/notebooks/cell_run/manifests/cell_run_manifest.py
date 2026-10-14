"""Cell run manifests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CellRunManifestStatus(StrEnum):
    """Where a cell run manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CellRunManifest:
    """The record of a cell run manifest and its current status."""

    code: str
    name: str
    owner_team: str
    threshold: float
    accuracy: float
    sequence: int
    status: CellRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CellRunManifestStatus) -> bool:
        match self.status:
            case CellRunManifestStatus.DRAFT:
                return next_ == CellRunManifestStatus.PENDING or next_ == CellRunManifestStatus.ACTIVE
            case CellRunManifestStatus.PENDING:
                match next_:
                    case CellRunManifestStatus.SUSPENDED | CellRunManifestStatus.CLOSED:
                        return True
                return False
            case CellRunManifestStatus.ACTIVE:
                return next_ == CellRunManifestStatus.SUSPENDED or next_ == CellRunManifestStatus.CLOSED
            case CellRunManifestStatus.SUSPENDED:
                match next_:
                    case CellRunManifestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(float(self.sequence) - self.accuracy, 2)

    def copy(self) -> CellRunManifest:
        return CellRunManifest(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            threshold=self.threshold,
            accuracy=self.accuracy,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_cell_run_manifest(code: str, name: str) -> CellRunManifest:
    """Starts a cell run manifest in status draft."""
    return CellRunManifest(
        code=code,
        name=name,
        owner_team="",
        threshold=0.0,
        accuracy=0.0,
        sequence=0,
        status=CellRunManifestStatus.DRAFT,
    )


class CellRunManifestRule(Protocol):
    """A rule a cell run manifest must pass. Check returns its problems, or none."""

    def check(self, item: CellRunManifest) -> list[str]: ...


@dataclass
class CellRunManifestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: CellRunManifest) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunManifestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CellRunManifest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunManifestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CellRunManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class CellRunManifestValidator:
    """Runs every rule of a cell run manifest."""

    rules: list[CellRunManifestRule]

    def validate(self, item: CellRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_manifest_validator() -> CellRunManifestValidator:
    return CellRunManifestValidator(
        rules=[CellRunManifestThresholdRangeRule(min=8.9, max=1928.6), CellRunManifestOwnerTeamLengthRule(max_length=64), CellRunManifestAllowedCodeRule(allowed=["default", "weighted"])],
    )


class CellRunManifestStore(Protocol):
    """Keeps cell run manifests by code."""

    def find(self, code: str) -> CellRunManifest | None: ...

    def save(self, item: CellRunManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunManifest]: ...


@dataclass
class MemoryCellRunManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunManifest]
    order: list[str]

    def find(self, code: str) -> CellRunManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunManifest) -> None:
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

    def list(self) -> list[CellRunManifest]:
        out: list[CellRunManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_manifest_store() -> CellRunManifestStore:
    return MemoryCellRunManifestStore(items={}, order=[])


@dataclass
class CachedCellRunManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunManifestStore
    entries: dict[str, CellRunManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunManifest]:
        return self.inner.list()


def new_cached_cell_run_manifest_store(
    inner: MemoryCellRunManifestStore,
    ttl: int,
    clock: Clock,
) -> CellRunManifestStore:
    return CachedCellRunManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunManifestQuery:
    """Selects cell run manifests. Empty fields match all."""

    owner_team: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunManifest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunManifest]) -> list[CellRunManifest]:
        matched: list[CellRunManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_manifests(store: CellRunManifestStore, query: CellRunManifestQuery) -> list[CellRunManifest]:
    return query.apply(store.list())


class CellRunManifestStep(Protocol):
    """One step of the cell run manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunManifest, value: float) -> float: ...


@dataclass
class MinimumCellRunManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCellRunManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CellRunManifestSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: CellRunManifest, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class PercentCellRunManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCellRunManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CellRunManifestEngine:
    """Runs the cell run manifest steps in order and keeps a trace of each."""

    steps: list[CellRunManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunManifest) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_manifest_engine() -> CellRunManifestEngine:
    return CellRunManifestEngine(
        steps=[MinimumCellRunManifestAdjuster(minimum=26.8), CapCellRunManifestAdjuster(cap=21062.0), CellRunManifestSequenceOffsetAdjuster(weight=1.68), PercentCellRunManifestAdjuster(percent=1.0), TieredCellRunManifestAdjuster(bounds=[3480.0, 8227.0, 9654.0], rates=[0.83, 1.04, 1.0])],
        trace=[],
        floor=2.3,
        ceiling=37642.6,
    )


@dataclass
class CellRunManifestView:
    """How screens and exports show a cell run manifest."""

    code_text: str
    name_text: str
    owner_team: str
    threshold: str
    accuracy: str
    sequence: str
    status_label: str


def to_cell_run_manifest_view(item: CellRunManifest) -> CellRunManifestView:
    return CellRunManifestView(
        code_text=item.code,
        name_text=truncate(item.name, 64),
        owner_team=truncate(item.owner_team, 40),
        threshold=format(item.threshold, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_manifest_views(items: list[CellRunManifest]) -> list[CellRunManifestView]:
    views: list[CellRunManifestView] = []
    for item in items:
        views.append(to_cell_run_manifest_view(item))
    return views


def sum_cell_run_manifest_view(view: CellRunManifestView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_accuracy = float(view.accuracy)
    parsed_sequence = int(view.sequence)
    return parsed_threshold + parsed_accuracy + float(parsed_sequence)


@dataclass
class CellRunManifestService:
    """Moves cell run manifests through their life cycle and keeps a journal of what it did."""

    store: CellRunManifestStore
    validator: CellRunManifestValidator
    clock: Clock
    journal: list[str]
    engine: CellRunManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunManifestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run manifest {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_cell_run_manifest_service(store: CellRunManifestStore, clock: Clock) -> CellRunManifestService:
    return CellRunManifestService(
        store=store,
        validator=default_cell_run_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_manifest_engine(),
    )


def cell_run_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cell_run_manifest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_cell_run_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
