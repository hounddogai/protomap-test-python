"""Manual export allocations: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_segment.batched_notebook_baseline import BatchedNotebookBaseline
from acme_data.domains.notebooks.notebook.notebook_segment.legacy_notebook_segment import (
    normalize_legacy_notebook_segment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualExportAllocationStatus(StrEnum):
    """Where a manual export allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualExportAllocation:
    """A manual export allocation. Its code is unique within a tenant."""

    code: str
    label: str
    margin: float
    job_id: str
    model_id: str
    summary: str
    owner_id: str
    pinned: bool
    score: float
    sample_rate: float
    ceiling: float
    status: ManualExportAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExportAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualExportAllocationStatus) -> bool:
        match self.status:
            case ManualExportAllocationStatus.IDLE:
                match next_:
                    case ManualExportAllocationStatus.READY | ManualExportAllocationStatus.DRAINING:
                        return True
                return False
            case ManualExportAllocationStatus.WARMING:
                match next_:
                    case ManualExportAllocationStatus.DRAINING | ManualExportAllocationStatus.STOPPED:
                        return True
                return False
            case ManualExportAllocationStatus.READY:
                return next_ == ManualExportAllocationStatus.DRAINING or next_ == ManualExportAllocationStatus.STOPPED
            case ManualExportAllocationStatus.DRAINING:
                return next_ == ManualExportAllocationStatus.STOPPED
        return False

    def move_to(self, next_: ManualExportAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual export allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(self.score * self.sample_rate, 2)

    def copy(self) -> ManualExportAllocation:
        return ManualExportAllocation(
            code=self.code,
            label=self.label,
            margin=self.margin,
            job_id=self.job_id,
            model_id=self.model_id,
            summary=self.summary,
            owner_id=self.owner_id,
            pinned=self.pinned,
            score=self.score,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_export_allocation(code: str, label: str) -> ManualExportAllocation:
    """Starts a manual export allocation in status idle."""
    return ManualExportAllocation(
        code=code,
        label=label,
        margin=0.0,
        job_id="",
        model_id="",
        summary="",
        owner_id="",
        pinned=False,
        score=0.0,
        sample_rate=0.0,
        ceiling=0.0,
        status=ManualExportAllocationStatus.IDLE,
    )


class ManualExportAllocationRule(Protocol):
    """A rule a manual export allocation must pass. Check returns its problems, or none."""

    def check(self, item: ManualExportAllocation) -> list[str]: ...


@dataclass
class ManualExportAllocationRequiredCodeRule:
    message: str

    def check(self, item: ManualExportAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExportAllocationJobIdLengthRule:
    max_length: int

    def check(self, item: ManualExportAllocation) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExportAllocationRequiredLabelRule:
    message: str

    def check(self, item: ManualExportAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExportAllocationValidator:
    """Runs every rule of a manual export allocation."""

    rules: list[ManualExportAllocationRule]

    def validate(self, item: ManualExportAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualExportAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExportAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_export_allocation_validator() -> ManualExportAllocationValidator:
    return ManualExportAllocationValidator(
        rules=[ManualExportAllocationRequiredCodeRule(message="manual export allocation needs an entry"), ManualExportAllocationJobIdLengthRule(max_length=1000), ManualExportAllocationRequiredLabelRule(message="manual export allocation needs a value")],
    )


class ManualExportAllocationStore(Protocol):
    """Keeps manual export allocations by code."""

    def find(self, code: str) -> ManualExportAllocation | None: ...

    def save(self, item: ManualExportAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExportAllocation]: ...


@dataclass
class MemoryManualExportAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExportAllocation]
    order: list[str]

    def find(self, code: str) -> ManualExportAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExportAllocation) -> None:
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

    def list(self) -> list[ManualExportAllocation]:
        out: list[ManualExportAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_export_allocation_store() -> ManualExportAllocationStore:
    return MemoryManualExportAllocationStore(items={}, order=[])


@dataclass
class CachedManualExportAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExportAllocationStore
    entries: dict[str, ManualExportAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExportAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExportAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExportAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExportAllocation]:
        return self.inner.list()


def new_cached_manual_export_allocation_store(
    inner: MemoryManualExportAllocationStore,
    ttl: int,
    clock: Clock,
) -> ManualExportAllocationStore:
    return CachedManualExportAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExportAllocationQuery:
    """Selects manual export allocations. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExportAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExportAllocation]) -> list[ManualExportAllocation]:
        matched: list[ManualExportAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_export_allocations(
    store: ManualExportAllocationStore,
    query: ManualExportAllocationQuery,
) -> list[ManualExportAllocation]:
    return query.apply(store.list())


class ManualExportAllocationStep(Protocol):
    """One step of the manual export allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualExportAllocation, value: float) -> float: ...


@dataclass
class RoundingManualExportAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualExportAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedManualExportAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualExportAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualExportAllocationCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ManualExportAllocation, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class PercentManualExportAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualExportAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualExportAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualExportAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualExportAllocationEngine:
    """Runs the manual export allocation steps in order and keeps a trace of each."""

    steps: list[ManualExportAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualExportAllocation) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ManualExportAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_export_allocation_engine(flags: Registry) -> ManualExportAllocationEngine:
    return ManualExportAllocationEngine(
        steps=[RoundingManualExportAllocationAdjuster(step=0.5), FlaggedManualExportAllocationAdjuster(flags=flags, flag="manual-export-allocation-weighted", percent=0.3), ManualExportAllocationCeilingOffsetAdjuster(weight=0.38), PercentManualExportAllocationAdjuster(percent=0.3), CapManualExportAllocationAdjuster(cap=47888.0)],
        trace=[],
        floor=4.3,
        ceiling=29409.6,
    )


@dataclass
class ManualExportAllocationService:
    """Moves manual export allocations through their life cycle and keeps a journal of what it did."""

    store: ManualExportAllocationStore
    validator: ManualExportAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ManualExportAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual export allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualExportAllocationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual export allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualExportAllocationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual export allocation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_export_allocation_service(
    store: ManualExportAllocationStore,
    clock: Clock,
    flags: Registry,
) -> ManualExportAllocationService:
    return ManualExportAllocationService(
        store=store,
        validator=default_manual_export_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_export_allocation_engine(flags),
    )


def probe_manual_export_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-export-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_export_allocation_code(code: str) -> str:
    """Puts a manual export allocation code in its canonical MEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MEA-"):
        return clean
    return f"MEA-{clean.replace(' ', '-')}"


def manual_export_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_batched_notebook_baselines_for_allocation(items: list[BatchedNotebookBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_manual_export_allocations_from_baseline(
    items: list[BatchedNotebookBaseline],
) -> list[ManualExportAllocation]:
    out: list[ManualExportAllocation] = []
    for item in items:
        derived = new_manual_export_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_manual_export_allocation(item: ManualExportAllocation) -> str:
    return normalize_legacy_notebook_segment_code(item.code)
