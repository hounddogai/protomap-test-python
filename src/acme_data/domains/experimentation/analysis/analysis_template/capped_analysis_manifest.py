"""Capped analysis manifests: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedAnalysisManifestStatus(StrEnum):
    """Where a capped analysis manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedAnalysisManifest:
    """A capped analysis manifest as the analysis team keeps it."""

    code: str
    name: str
    batch_size: int
    label: str
    notes: str
    description: str
    visible: bool
    approved: bool
    freshness_hours: int
    minimum: float
    status: CappedAnalysisManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAnalysisManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedAnalysisManifestStatus) -> bool:
        match self.status:
            case CappedAnalysisManifestStatus.NEW:
                return next_ == CappedAnalysisManifestStatus.DONE
            case CappedAnalysisManifestStatus.QUEUED:
                match next_:
                    case CappedAnalysisManifestStatus.RUNNING:
                        return True
                return False
            case CappedAnalysisManifestStatus.RUNNING:
                return next_ == CappedAnalysisManifestStatus.DONE or next_ == CappedAnalysisManifestStatus.FAILED
            case CappedAnalysisManifestStatus.DONE:
                return next_ == CappedAnalysisManifestStatus.FAILED
        return False

    def move_to(self, next_: CappedAnalysisManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped analysis manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.freshness_hours) + float(self.batch_size), 2)

    def copy(self) -> CappedAnalysisManifest:
        return CappedAnalysisManifest(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            label=self.label,
            notes=self.notes,
            description=self.description,
            visible=self.visible,
            approved=self.approved,
            freshness_hours=self.freshness_hours,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_analysis_manifest(code: str, name: str) -> CappedAnalysisManifest:
    """Starts a capped analysis manifest in status new."""
    return CappedAnalysisManifest(
        code=code,
        name=name,
        batch_size=0,
        label="",
        notes="",
        description="",
        visible=False,
        approved=False,
        freshness_hours=0,
        minimum=0.0,
        status=CappedAnalysisManifestStatus.NEW,
    )


class CappedAnalysisManifestRule(Protocol):
    """A rule a capped analysis manifest must pass. Check returns its problems, or none."""

    def check(self, item: CappedAnalysisManifest) -> list[str]: ...


@dataclass
class CappedAnalysisManifestCodePrefixRule:
    prefix: str

    def check(self, item: CappedAnalysisManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedAnalysisManifestRequiredCodeRule:
    message: str

    def check(self, item: CappedAnalysisManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAnalysisManifestNotesLengthRule:
    max_length: int

    def check(self, item: CappedAnalysisManifest) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAnalysisManifestValidator:
    """Runs every rule of a capped analysis manifest."""

    rules: list[CappedAnalysisManifestRule]

    def validate(self, item: CappedAnalysisManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedAnalysisManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAnalysisManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_analysis_manifest_validator() -> CappedAnalysisManifestValidator:
    return CappedAnalysisManifestValidator(
        rules=[CappedAnalysisManifestCodePrefixRule(prefix="OPS"), CappedAnalysisManifestRequiredCodeRule(message="capped analysis manifest needs a value"), CappedAnalysisManifestNotesLengthRule(max_length=120)],
    )


class CappedAnalysisManifestStore(Protocol):
    """Keeps capped analysis manifests by code."""

    def find(self, code: str) -> CappedAnalysisManifest | None: ...

    def save(self, item: CappedAnalysisManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAnalysisManifest]: ...


@dataclass
class MemoryCappedAnalysisManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAnalysisManifest]
    order: list[str]

    def find(self, code: str) -> CappedAnalysisManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAnalysisManifest) -> None:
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

    def list(self) -> list[CappedAnalysisManifest]:
        out: list[CappedAnalysisManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_analysis_manifest_store() -> CappedAnalysisManifestStore:
    return MemoryCappedAnalysisManifestStore(items={}, order=[])


@dataclass
class CachedCappedAnalysisManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAnalysisManifestStore
    entries: dict[str, CappedAnalysisManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAnalysisManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAnalysisManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAnalysisManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAnalysisManifest]:
        return self.inner.list()


def new_cached_capped_analysis_manifest_store(
    inner: MemoryCappedAnalysisManifestStore,
    ttl: int,
    clock: Clock,
) -> CappedAnalysisManifestStore:
    return CachedCappedAnalysisManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAnalysisManifestQuery:
    """Selects capped analysis manifests. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAnalysisManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAnalysisManifest]) -> list[CappedAnalysisManifest]:
        matched: list[CappedAnalysisManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_analysis_manifests(
    store: CappedAnalysisManifestStore,
    query: CappedAnalysisManifestQuery,
) -> list[CappedAnalysisManifest]:
    return query.apply(store.list())


class CappedAnalysisManifestFactor(Protocol):
    """One step of the capped analysis manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAnalysisManifest, value: float) -> float: ...


@dataclass
class PercentCappedAnalysisManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedAnalysisManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedAnalysisManifestMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: CappedAnalysisManifest, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class CapCappedAnalysisManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedAnalysisManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCappedAnalysisManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedAnalysisManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedAnalysisManifestEngine:
    """Runs the capped analysis manifest steps in order and keeps a trace of each."""

    steps: list[CappedAnalysisManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedAnalysisManifest) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedAnalysisManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_analysis_manifest_engine() -> CappedAnalysisManifestEngine:
    return CappedAnalysisManifestEngine(
        steps=[PercentCappedAnalysisManifestAdjuster(percent=17.3), CappedAnalysisManifestMinimumOffsetAdjuster(weight=1.66), CapCappedAnalysisManifestAdjuster(cap=3346.0), MinimumCappedAnalysisManifestAdjuster(minimum=15.7)],
        trace=[],
        floor=3.1,
        ceiling=55941.3,
    )


@dataclass
class CappedAnalysisManifestView:
    """How screens and exports show a capped analysis manifest."""

    code: str
    name: str
    batch_size: str
    label: str
    notes: str
    description_text: str
    visible_text: str
    approved: str
    freshness_hours_text: str
    minimum: str
    status_label: str


def to_capped_analysis_manifest_view(item: CappedAnalysisManifest) -> CappedAnalysisManifestView:
    return CappedAnalysisManifestView(
        code=item.code,
        name=item.name,
        batch_size=str(item.batch_size),
        label=item.label,
        notes=item.notes,
        description_text=truncate(item.description, 80),
        visible_text=f"{item.visible}",
        approved=f"{item.approved}",
        freshness_hours_text=str(item.freshness_hours),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_analysis_manifest_views(items: list[CappedAnalysisManifest]) -> list[CappedAnalysisManifestView]:
    views: list[CappedAnalysisManifestView] = []
    for item in items:
        views.append(to_capped_analysis_manifest_view(item))
    return views


def sum_capped_analysis_manifest_view(view: CappedAnalysisManifestView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_minimum = float(view.minimum)
    return float(parsed_batch_size) + float(parsed_freshness_hours) + parsed_minimum


@dataclass
class CappedAnalysisManifestCoordinator:
    """Moves capped analysis manifests through their life cycle and keeps a journal of what it did."""

    store: CappedAnalysisManifestStore
    validator: CappedAnalysisManifestValidator
    clock: Clock
    journal: list[str]
    engine: CappedAnalysisManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped analysis manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedAnalysisManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped analysis manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedAnalysisManifestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped analysis manifest {code} not found")
        result = self.engine.evaluate(item)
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


def new_capped_analysis_manifest_coordinator(
    store: CappedAnalysisManifestStore,
    clock: Clock,
) -> CappedAnalysisManifestCoordinator:
    return CappedAnalysisManifestCoordinator(
        store=store,
        validator=default_capped_analysis_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_analysis_manifest_engine(),
    )


def capped_analysis_manifest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_capped_analysis_manifest_code(code: str) -> str:
    """Puts a capped analysis manifest code in its canonical CAM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CAM-"):
        return clean
    return f"CAM-{clean.replace(' ', '-')}"


def probe_capped_analysis_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-analysis-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_analysis_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
