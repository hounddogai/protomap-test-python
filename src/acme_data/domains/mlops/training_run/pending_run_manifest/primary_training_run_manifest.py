"""Primary training run manifests: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryTrainingRunManifestStatus(StrEnum):
    """Where a primary training run manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryTrainingRunManifest:
    """The record of a primary training run manifest and its current status."""

    code: str
    label: str
    owner_id: str
    version: int
    discount: float
    summary: str
    owner_team: str
    status: PrimaryTrainingRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTrainingRunManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryTrainingRunManifestStatus) -> bool:
        match self.status:
            case PrimaryTrainingRunManifestStatus.PROPOSED:
                match next_:
                    case PrimaryTrainingRunManifestStatus.REJECTED | PrimaryTrainingRunManifestStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryTrainingRunManifestStatus.APPROVED:
                return next_ == PrimaryTrainingRunManifestStatus.WITHDRAWN
            case PrimaryTrainingRunManifestStatus.REJECTED:
                return next_ == PrimaryTrainingRunManifestStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryTrainingRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary training run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.version) - self.discount, 2)

    def copy(self) -> PrimaryTrainingRunManifest:
        return PrimaryTrainingRunManifest(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            version=self.version,
            discount=self.discount,
            summary=self.summary,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_training_run_manifest(code: str, label: str) -> PrimaryTrainingRunManifest:
    """Starts a primary training run manifest in status proposed."""
    return PrimaryTrainingRunManifest(
        code=code,
        label=label,
        owner_id="",
        version=0,
        discount=0.0,
        summary="",
        owner_team="",
        status=PrimaryTrainingRunManifestStatus.PROPOSED,
    )


class PrimaryTrainingRunManifestRule(Protocol):
    """A rule a primary training run manifest must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryTrainingRunManifest) -> list[str]: ...


@dataclass
class PrimaryTrainingRunManifestCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryTrainingRunManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTrainingRunManifestLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryTrainingRunManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTrainingRunManifestOwnerIdLengthRule:
    max_length: int

    def check(self, item: PrimaryTrainingRunManifest) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTrainingRunManifestValidator:
    """Runs every rule of a primary training run manifest."""

    rules: list[PrimaryTrainingRunManifestRule]

    def validate(self, item: PrimaryTrainingRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryTrainingRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryTrainingRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_training_run_manifest_validator() -> PrimaryTrainingRunManifestValidator:
    return PrimaryTrainingRunManifestValidator(
        rules=[PrimaryTrainingRunManifestCodeLengthRule(max_length=120), PrimaryTrainingRunManifestLabelLengthRule(max_length=32), PrimaryTrainingRunManifestOwnerIdLengthRule(max_length=3600)],
    )


class PrimaryTrainingRunManifestStore(Protocol):
    """Keeps primary training run manifests by code."""

    def find(self, code: str) -> PrimaryTrainingRunManifest | None: ...

    def save(self, item: PrimaryTrainingRunManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryTrainingRunManifest]: ...


@dataclass
class MemoryPrimaryTrainingRunManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryTrainingRunManifest]
    order: list[str]

    def find(self, code: str) -> PrimaryTrainingRunManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryTrainingRunManifest) -> None:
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

    def list(self) -> list[PrimaryTrainingRunManifest]:
        out: list[PrimaryTrainingRunManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_training_run_manifest_store() -> PrimaryTrainingRunManifestStore:
    return MemoryPrimaryTrainingRunManifestStore(items={}, order=[])


@dataclass
class CachedPrimaryTrainingRunManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryTrainingRunManifestStore
    entries: dict[str, PrimaryTrainingRunManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryTrainingRunManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryTrainingRunManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryTrainingRunManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryTrainingRunManifest]:
        return self.inner.list()


def new_cached_primary_training_run_manifest_store(
    inner: MemoryPrimaryTrainingRunManifestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryTrainingRunManifestStore:
    return CachedPrimaryTrainingRunManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryTrainingRunManifestQuery:
    """Selects primary training run manifests. Empty fields match all."""

    owner_team: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryTrainingRunManifest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryTrainingRunManifest]) -> list[PrimaryTrainingRunManifest]:
        matched: list[PrimaryTrainingRunManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_training_run_manifests(
    store: PrimaryTrainingRunManifestStore,
    query: PrimaryTrainingRunManifestQuery,
) -> list[PrimaryTrainingRunManifest]:
    return query.apply(store.list())


class PrimaryTrainingRunManifestFactor(Protocol):
    """One step of the primary training run manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryTrainingRunManifest, value: float) -> float: ...


@dataclass
class MinimumPrimaryTrainingRunManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryTrainingRunManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimaryTrainingRunManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryTrainingRunManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryTrainingRunManifestDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: PrimaryTrainingRunManifest, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class PrimaryTrainingRunManifestEngine:
    """Runs the primary training run manifest steps in order and keeps a trace of each."""

    steps: list[PrimaryTrainingRunManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryTrainingRunManifest) -> float:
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

    def evaluate_all(self, items: list[PrimaryTrainingRunManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_training_run_manifest_engine() -> PrimaryTrainingRunManifestEngine:
    return PrimaryTrainingRunManifestEngine(
        steps=[MinimumPrimaryTrainingRunManifestAdjuster(minimum=17.1), RoundingPrimaryTrainingRunManifestAdjuster(step=0.5), PrimaryTrainingRunManifestDiscountOffsetAdjuster(weight=0.99)],
        trace=[],
        floor=4.7,
        ceiling=43047.2,
    )


@dataclass
class PrimaryTrainingRunManifestManager:
    """Moves primary training run manifests through their life cycle and keeps a journal of what it did."""

    store: PrimaryTrainingRunManifestStore
    validator: PrimaryTrainingRunManifestValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryTrainingRunManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryTrainingRunManifestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryTrainingRunManifestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run manifest {code} not found")
        result = self.engine.price(item)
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


def new_primary_training_run_manifest_manager(
    store: PrimaryTrainingRunManifestStore,
    clock: Clock,
) -> PrimaryTrainingRunManifestManager:
    return PrimaryTrainingRunManifestManager(
        store=store,
        validator=default_primary_training_run_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_training_run_manifest_engine(),
    )


def probe_primary_training_run_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-training-run-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_training_run_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
