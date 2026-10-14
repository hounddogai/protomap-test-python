"""Manual notebook batches: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.rollup.fallback_parameter_milestone import FallbackParameterMilestone
from acme_data.domains.notebooks.parameter.rollup.strict_parameter_preference import (
    strict_parameter_preference_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ManualNotebookBatchStatus(StrEnum):
    """Where a manual notebook batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualNotebookBatch:
    """A manual notebook batch as the notebook team keeps it."""

    code: str
    label: str
    timezone: str
    window_days: int
    category: str
    segment: str
    owner_id: str
    created_at: int
    score: float
    weight: float
    title: str
    status: ManualNotebookBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualNotebookBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualNotebookBatchStatus) -> bool:
        match self.status:
            case ManualNotebookBatchStatus.CREATED:
                return next_ == ManualNotebookBatchStatus.PUBLISHED or next_ == ManualNotebookBatchStatus.RETIRED
            case ManualNotebookBatchStatus.VALIDATED:
                return next_ == ManualNotebookBatchStatus.PUBLISHED or next_ == ManualNotebookBatchStatus.RETIRED
            case ManualNotebookBatchStatus.PUBLISHED:
                match next_:
                    case ManualNotebookBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualNotebookBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual notebook batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(float(self.window_days) * self.score, 2)

    def copy(self) -> ManualNotebookBatch:
        return ManualNotebookBatch(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            window_days=self.window_days,
            category=self.category,
            segment=self.segment,
            owner_id=self.owner_id,
            created_at=self.created_at,
            score=self.score,
            weight=self.weight,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_notebook_batch(code: str, label: str) -> ManualNotebookBatch:
    """Starts a manual notebook batch in status created."""
    return ManualNotebookBatch(
        code=code,
        label=label,
        timezone="",
        window_days=0,
        category="",
        segment="",
        owner_id="",
        created_at=0,
        score=0.0,
        weight=0.0,
        title="",
        status=ManualNotebookBatchStatus.CREATED,
    )


class ManualNotebookBatchRule(Protocol):
    """A rule a manual notebook batch must pass. Check returns its problems, or none."""

    def check(self, item: ManualNotebookBatch) -> list[str]: ...


@dataclass
class ManualNotebookBatchRequiredCodeRule:
    message: str

    def check(self, item: ManualNotebookBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualNotebookBatchLabelLengthRule:
    max_length: int

    def check(self, item: ManualNotebookBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualNotebookBatchCodeLengthRule:
    max_length: int

    def check(self, item: ManualNotebookBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualNotebookBatchCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualNotebookBatch) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualNotebookBatchRequiredTimezoneRule:
    message: str

    def check(self, item: ManualNotebookBatch) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualNotebookBatchValidator:
    """Runs every rule of a manual notebook batch."""

    rules: list[ManualNotebookBatchRule]

    def validate(self, item: ManualNotebookBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualNotebookBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualNotebookBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_notebook_batch_validator() -> ManualNotebookBatchValidator:
    return ManualNotebookBatchValidator(
        rules=[ManualNotebookBatchRequiredCodeRule(message="manual notebook batch needs an entry"), ManualNotebookBatchLabelLengthRule(max_length=32), ManualNotebookBatchCodeLengthRule(max_length=255), ManualNotebookBatchCreatedAtRangeRule(min=80, max=86400), ManualNotebookBatchRequiredTimezoneRule(message="manual notebook batch needs an entry")],
    )


class ManualNotebookBatchStore(Protocol):
    """Keeps manual notebook batches by code."""

    def find(self, code: str) -> ManualNotebookBatch | None: ...

    def save(self, item: ManualNotebookBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualNotebookBatch]: ...


@dataclass
class MemoryManualNotebookBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualNotebookBatch]
    order: list[str]

    def find(self, code: str) -> ManualNotebookBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualNotebookBatch) -> None:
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

    def list(self) -> list[ManualNotebookBatch]:
        out: list[ManualNotebookBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_notebook_batch_store() -> ManualNotebookBatchStore:
    return MemoryManualNotebookBatchStore(items={}, order=[])


@dataclass
class CachedManualNotebookBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualNotebookBatchStore
    entries: dict[str, ManualNotebookBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualNotebookBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualNotebookBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualNotebookBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualNotebookBatch]:
        return self.inner.list()


def new_cached_manual_notebook_batch_store(
    inner: MemoryManualNotebookBatchStore,
    ttl: int,
    clock: Clock,
) -> ManualNotebookBatchStore:
    return CachedManualNotebookBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualNotebookBatchQuery:
    """Selects manual notebook batches. Empty fields match all."""

    category: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualNotebookBatch) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualNotebookBatch]) -> list[ManualNotebookBatch]:
        matched: list[ManualNotebookBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_notebook_batches(
    store: ManualNotebookBatchStore,
    query: ManualNotebookBatchQuery,
) -> list[ManualNotebookBatch]:
    return query.apply(store.list())


@dataclass
class ManualNotebookBatchWorkflow:
    """Moves manual notebook batches through their life cycle and keeps a journal of what it did."""

    store: ManualNotebookBatchStore
    validator: ManualNotebookBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual notebook batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualNotebookBatchStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual notebook batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualNotebookBatchStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_notebook_batch_workflow(
    store: ManualNotebookBatchStore,
    clock: Clock,
) -> ManualNotebookBatchWorkflow:
    return ManualNotebookBatchWorkflow(
        store=store,
        validator=default_manual_notebook_batch_validator(),
        clock=clock,
        journal=[],
    )


def manual_notebook_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_notebook_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_manual_notebook_batch(score: float) -> str:
    """Names the band a manual notebook batch score falls in."""
    if score < 50.3:
        return "high"
    if score < 55.5:
        return "critical"
    return "ok"


def normalize_manual_notebook_batch_code(code: str) -> str:
    """Puts a manual notebook batch code in its canonical MNB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MNB-"):
        return clean
    return f"MNB-{clean.replace(' ', '-')}"


def summarize_fallback_parameter_milestones_for_batch(items: list[FallbackParameterMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_manual_notebook_batches_from_milestone(
    items: list[FallbackParameterMilestone],
) -> list[ManualNotebookBatch]:
    out: list[ManualNotebookBatch] = []
    for item in items:
        derived = new_manual_notebook_batch(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_manual_notebook_batch(item: ManualNotebookBatch) -> float:
    return strict_parameter_preference_weight(3, True)
