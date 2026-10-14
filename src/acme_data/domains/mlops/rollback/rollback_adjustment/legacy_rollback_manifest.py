"""Legacy rollback manifests: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.schedule.scheduled_training_run_schedule import (
    ScheduledTrainingRunSchedule,
)
from acme_data.domains.mlops.training_run.schedule.training_run_draft import training_run_draft_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LegacyRollbackManifestStatus(StrEnum):
    """Where a legacy rollback manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyRollbackManifest:
    """One legacy rollback manifest, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    schema_version: int
    maximum: float
    margin: float
    rate: float
    sequence: int
    status: LegacyRollbackManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyRollbackManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyRollbackManifestStatus) -> bool:
        match self.status:
            case LegacyRollbackManifestStatus.IDLE:
                match next_:
                    case LegacyRollbackManifestStatus.READY | LegacyRollbackManifestStatus.DRAINING:
                        return True
                return False
            case LegacyRollbackManifestStatus.WARMING:
                return next_ == LegacyRollbackManifestStatus.READY or next_ == LegacyRollbackManifestStatus.STOPPED
            case LegacyRollbackManifestStatus.READY:
                match next_:
                    case LegacyRollbackManifestStatus.DRAINING | LegacyRollbackManifestStatus.STOPPED:
                        return True
                return False
            case LegacyRollbackManifestStatus.DRAINING:
                match next_:
                    case LegacyRollbackManifestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyRollbackManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy rollback manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'legacy rollback manifest'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.rate * float(self.schema_version), 2)

    def copy(self) -> LegacyRollbackManifest:
        return LegacyRollbackManifest(
            code=self.code,
            title=self.title,
            label=self.label,
            schema_version=self.schema_version,
            maximum=self.maximum,
            margin=self.margin,
            rate=self.rate,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_rollback_manifest(code: str, title: str) -> LegacyRollbackManifest:
    """Starts a legacy rollback manifest in status idle."""
    return LegacyRollbackManifest(
        code=code,
        title=title,
        label="",
        schema_version=0,
        maximum=0.0,
        margin=0.0,
        rate=0.0,
        sequence=0,
        status=LegacyRollbackManifestStatus.IDLE,
    )


class LegacyRollbackManifestRule(Protocol):
    """A rule a legacy rollback manifest must pass. Check returns its problems, or none."""

    def check(self, item: LegacyRollbackManifest) -> list[str]: ...


@dataclass
class LegacyRollbackManifestCodeLengthRule:
    max_length: int

    def check(self, item: LegacyRollbackManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRollbackManifestMaximumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyRollbackManifest) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class LegacyRollbackManifestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LegacyRollbackManifest) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class LegacyRollbackManifestValidator:
    """Runs every rule of a legacy rollback manifest."""

    rules: list[LegacyRollbackManifestRule]

    def validate(self, item: LegacyRollbackManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyRollbackManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyRollbackManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_rollback_manifest_validator() -> LegacyRollbackManifestValidator:
    return LegacyRollbackManifestValidator(
        rules=[LegacyRollbackManifestCodeLengthRule(max_length=32), LegacyRollbackManifestMaximumRangeRule(min=0.2, max=1339.4), LegacyRollbackManifestSchemaVersionRangeRule(min=32, max=32)],
    )


class LegacyRollbackManifestStore(Protocol):
    """Keeps legacy rollback manifests by code."""

    def find(self, code: str) -> LegacyRollbackManifest | None: ...

    def save(self, item: LegacyRollbackManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyRollbackManifest]: ...


@dataclass
class MemoryLegacyRollbackManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyRollbackManifest]
    order: list[str]

    def find(self, code: str) -> LegacyRollbackManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyRollbackManifest) -> None:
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

    def list(self) -> list[LegacyRollbackManifest]:
        out: list[LegacyRollbackManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_rollback_manifest_store() -> LegacyRollbackManifestStore:
    return MemoryLegacyRollbackManifestStore(items={}, order=[])


@dataclass
class CachedLegacyRollbackManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyRollbackManifestStore
    entries: dict[str, LegacyRollbackManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyRollbackManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyRollbackManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyRollbackManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyRollbackManifest]:
        return self.inner.list()


def new_cached_legacy_rollback_manifest_store(
    inner: MemoryLegacyRollbackManifestStore,
    ttl: int,
    clock: Clock,
) -> LegacyRollbackManifestStore:
    return CachedLegacyRollbackManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyRollbackManifestQuery:
    """Selects legacy rollback manifests. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyRollbackManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyRollbackManifest]) -> list[LegacyRollbackManifest]:
        matched: list[LegacyRollbackManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_rollback_manifests(
    store: LegacyRollbackManifestStore,
    query: LegacyRollbackManifestQuery,
) -> list[LegacyRollbackManifest]:
    return query.apply(store.list())


class LegacyRollbackManifestModifier(Protocol):
    """One step of the legacy rollback manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyRollbackManifest, value: float) -> float: ...


@dataclass
class MinimumLegacyRollbackManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyRollbackManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyRollbackManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyRollbackManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyRollbackManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyRollbackManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLegacyRollbackManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyRollbackManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyRollbackManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyRollbackManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyRollbackManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyRollbackManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyRollbackManifestEngine:
    """Runs the legacy rollback manifest steps in order and keeps a trace of each."""

    steps: list[LegacyRollbackManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyRollbackManifest) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[LegacyRollbackManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_rollback_manifest_engine(flags: Registry) -> LegacyRollbackManifestEngine:
    return LegacyRollbackManifestEngine(
        steps=[MinimumLegacyRollbackManifestAdjuster(minimum=33.8), FlaggedLegacyRollbackManifestAdjuster(flags=flags, flag="legacy-rollback-manifest-lenient", percent=-4.3), TieredLegacyRollbackManifestAdjuster(bounds=[1781.0, 2628.0, 4870.0, 8587.0], rates=[0.91, 1.19, 0.91, 1.01]), PercentLegacyRollbackManifestAdjuster(percent=-10.3), CapLegacyRollbackManifestAdjuster(cap=45957.0), RoundingLegacyRollbackManifestAdjuster(step=1.0)],
        trace=[],
        floor=2.8,
        ceiling=15820.6,
    )


@dataclass
class LegacyRollbackManifestView:
    """How screens and exports show a legacy rollback manifest."""

    code: str
    title: str
    label: str
    schema_version: str
    maximum_text: str
    margin: str
    rate: str
    sequence: str
    status_label: str


def to_legacy_rollback_manifest_view(item: LegacyRollbackManifest) -> LegacyRollbackManifestView:
    return LegacyRollbackManifestView(
        code=item.code,
        title=item.title,
        label=item.label,
        schema_version=str(item.schema_version),
        maximum_text=format(item.maximum, ".2f"),
        margin=format(item.margin, ".2f"),
        rate=format(item.rate, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_rollback_manifest_views(items: list[LegacyRollbackManifest]) -> list[LegacyRollbackManifestView]:
    views: list[LegacyRollbackManifestView] = []
    for item in items:
        views.append(to_legacy_rollback_manifest_view(item))
    return views


def sum_legacy_rollback_manifest_view(view: LegacyRollbackManifestView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_maximum = float(view.maximum_text)
    parsed_margin = float(view.margin)
    return float(parsed_schema_version) + parsed_maximum + parsed_margin


@dataclass
class LegacyRollbackManifestDesk:
    """Moves legacy rollback manifests through their life cycle and keeps a journal of what it did."""

    store: LegacyRollbackManifestStore
    validator: LegacyRollbackManifestValidator
    clock: Clock
    journal: list[str]
    engine: LegacyRollbackManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rollback manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyRollbackManifestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rollback manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyRollbackManifestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rollback manifest {code} not found")
        result = self.engine.compute(item)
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


def new_legacy_rollback_manifest_desk(
    store: LegacyRollbackManifestStore,
    clock: Clock,
    flags: Registry,
) -> LegacyRollbackManifestDesk:
    return LegacyRollbackManifestDesk(
        store=store,
        validator=default_legacy_rollback_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_rollback_manifest_engine(flags),
    )


def merge_legacy_rollback_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_rollback_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def legacy_rollback_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_training_run_schedules_for_manifest(
    items: list[ScheduledTrainingRunSchedule],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_legacy_rollback_manifests_from_schedule(
    items: list[ScheduledTrainingRunSchedule],
) -> list[LegacyRollbackManifest]:
    out: list[LegacyRollbackManifest] = []
    for item in items:
        derived = new_legacy_rollback_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_legacy_rollback_manifest(item: LegacyRollbackManifest) -> float:
    return training_run_draft_weight(4, True)
