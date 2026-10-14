"""Lenient notebook policies: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.allocation.notebook_allocation import classify_notebook_allocation
from acme_data.domains.notebooks.notebook.allocation.notebook_snapshot import NotebookSnapshot
from acme_data.domains.notebooks.schedule.group.schedule_group import ScheduleGroup
from acme_data.domains.notebooks.schedule.group.schedule_preference import classify_schedule_preference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientNotebookPolicyStatus(StrEnum):
    """Where a lenient notebook policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientNotebookPolicy:
    """A lenient notebook policy. Its code is unique within a tenant."""

    code: str
    title: str
    partition: str
    approved: bool
    score: float
    row_count: int
    notes: str
    ends_at: int
    model_id: str
    schema_version: int
    status: LenientNotebookPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientNotebookPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientNotebookPolicyStatus) -> bool:
        match self.status:
            case LenientNotebookPolicyStatus.PLANNED:
                return next_ == LenientNotebookPolicyStatus.IN_PROGRESS or next_ == LenientNotebookPolicyStatus.COMPLETED
            case LenientNotebookPolicyStatus.SCHEDULED:
                match next_:
                    case LenientNotebookPolicyStatus.CANCELLED:
                        return True
                return False
            case LenientNotebookPolicyStatus.IN_PROGRESS:
                match next_:
                    case LenientNotebookPolicyStatus.COMPLETED:
                        return True
                return False
            case LenientNotebookPolicyStatus.COMPLETED:
                match next_:
                    case LenientNotebookPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientNotebookPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient notebook policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(self.score + float(self.ends_at), 2)

    def copy(self) -> LenientNotebookPolicy:
        return LenientNotebookPolicy(
            code=self.code,
            title=self.title,
            partition=self.partition,
            approved=self.approved,
            score=self.score,
            row_count=self.row_count,
            notes=self.notes,
            ends_at=self.ends_at,
            model_id=self.model_id,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_notebook_policy(code: str, title: str) -> LenientNotebookPolicy:
    """Starts a lenient notebook policy in status planned."""
    return LenientNotebookPolicy(
        code=code,
        title=title,
        partition="",
        approved=False,
        score=0.0,
        row_count=0,
        notes="",
        ends_at=0,
        model_id="",
        schema_version=0,
        status=LenientNotebookPolicyStatus.PLANNED,
    )


class LenientNotebookPolicyRule(Protocol):
    """A rule a lenient notebook policy must pass. Check returns its problems, or none."""

    def check(self, item: LenientNotebookPolicy) -> list[str]: ...


@dataclass
class LenientNotebookPolicyRequiredNotesRule:
    message: str

    def check(self, item: LenientNotebookPolicy) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientNotebookPolicyScoreRangeRule:
    min: float
    max: float

    def check(self, item: LenientNotebookPolicy) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientNotebookPolicySchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientNotebookPolicy) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class LenientNotebookPolicyRequiredPartitionRule:
    message: str

    def check(self, item: LenientNotebookPolicy) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientNotebookPolicyValidator:
    """Runs every rule of a lenient notebook policy."""

    rules: list[LenientNotebookPolicyRule]

    def validate(self, item: LenientNotebookPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientNotebookPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientNotebookPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_notebook_policy_validator() -> LenientNotebookPolicyValidator:
    return LenientNotebookPolicyValidator(
        rules=[LenientNotebookPolicyRequiredNotesRule(message="lenient notebook policy needs a value"), LenientNotebookPolicyScoreRangeRule(min=0.8, max=548.3), LenientNotebookPolicySchemaVersionRangeRule(min=64, max=120), LenientNotebookPolicyRequiredPartitionRule(message="lenient notebook policy needs a value")],
    )


class LenientNotebookPolicyStore(Protocol):
    """Keeps lenient notebook policies by code."""

    def find(self, code: str) -> LenientNotebookPolicy | None: ...

    def save(self, item: LenientNotebookPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientNotebookPolicy]: ...


@dataclass
class MemoryLenientNotebookPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientNotebookPolicy]
    order: list[str]

    def find(self, code: str) -> LenientNotebookPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientNotebookPolicy) -> None:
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

    def list(self) -> list[LenientNotebookPolicy]:
        out: list[LenientNotebookPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_notebook_policy_store() -> LenientNotebookPolicyStore:
    return MemoryLenientNotebookPolicyStore(items={}, order=[])


@dataclass
class CachedLenientNotebookPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientNotebookPolicyStore
    entries: dict[str, LenientNotebookPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientNotebookPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientNotebookPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientNotebookPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientNotebookPolicy]:
        return self.inner.list()


def new_cached_lenient_notebook_policy_store(
    inner: MemoryLenientNotebookPolicyStore,
    ttl: int,
    clock: Clock,
) -> LenientNotebookPolicyStore:
    return CachedLenientNotebookPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientNotebookPolicyQuery:
    """Selects lenient notebook policies. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientNotebookPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientNotebookPolicy]) -> list[LenientNotebookPolicy]:
        matched: list[LenientNotebookPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_notebook_policies(
    store: LenientNotebookPolicyStore,
    query: LenientNotebookPolicyQuery,
) -> list[LenientNotebookPolicy]:
    return query.apply(store.list())


class LenientNotebookPolicyAdjuster(Protocol):
    """One step of the lenient notebook policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientNotebookPolicy, value: float) -> float: ...


@dataclass
class RoundingLenientNotebookPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientNotebookPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleLenientNotebookPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientNotebookPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientNotebookPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientNotebookPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientNotebookPolicyEngine:
    """Runs the lenient notebook policy steps in order and keeps a trace of each."""

    steps: list[LenientNotebookPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientNotebookPolicy) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientNotebookPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_notebook_policy_engine() -> LenientNotebookPolicyEngine:
    return LenientNotebookPolicyEngine(
        steps=[RoundingLenientNotebookPolicyAdjuster(step=0.25), TitleLenientNotebookPolicyAdjuster(factors={"north": 1.12}), PercentLenientNotebookPolicyAdjuster(percent=8.4)],
        trace=[],
        floor=0.1,
        ceiling=53232.1,
    )


@dataclass
class LenientNotebookPolicyManager:
    """Moves lenient notebook policies through their life cycle and keeps a journal of what it did."""

    store: LenientNotebookPolicyStore
    validator: LenientNotebookPolicyValidator
    clock: Clock
    journal: list[str]
    engine: LenientNotebookPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientNotebookPolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientNotebookPolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook policy {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_notebook_policy_manager(
    store: LenientNotebookPolicyStore,
    clock: Clock,
) -> LenientNotebookPolicyManager:
    return LenientNotebookPolicyManager(
        store=store,
        validator=default_lenient_notebook_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_notebook_policy_engine(),
    )


def normalize_lenient_notebook_policy_code(code: str) -> str:
    """Puts a lenient notebook policy code in its canonical LNP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LNP-"):
        return clean
    return f"LNP-{clean.replace(' ', '-')}"


def merge_lenient_notebook_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_lenient_notebook_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-notebook-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_notebook_snapshots_for_policy(items: list[NotebookSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_lenient_notebook_policies_from_snapshot(items: list[NotebookSnapshot]) -> list[LenientNotebookPolicy]:
    out: list[LenientNotebookPolicy] = []
    for item in items:
        derived = new_lenient_notebook_policy(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_lenient_notebook_policy(item: LenientNotebookPolicy) -> str:
    return classify_notebook_allocation(item.weighted_load())


def summarize_schedule_groups_for_policy(items: list[ScheduleGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_lenient_notebook_policies_from_group(items: list[ScheduleGroup]) -> list[LenientNotebookPolicy]:
    out: list[LenientNotebookPolicy] = []
    for item in items:
        derived = new_lenient_notebook_policy(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_lenient_notebook_policy(item: LenientNotebookPolicy) -> str:
    return classify_schedule_preference(item.weighted_load())
