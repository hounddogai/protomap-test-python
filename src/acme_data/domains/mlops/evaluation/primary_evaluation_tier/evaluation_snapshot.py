"""Evaluation snapshots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class EvaluationSnapshotStatus(StrEnum):
    """Where a evaluation snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class EvaluationSnapshot:
    """A evaluation snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    expires_at: int
    model_id: str
    status: EvaluationSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: EvaluationSnapshotStatus) -> bool:
        match self.status:
            case EvaluationSnapshotStatus.DRAFT:
                return next_ == EvaluationSnapshotStatus.SUSPENDED
            case EvaluationSnapshotStatus.PENDING:
                return next_ == EvaluationSnapshotStatus.SUSPENDED or next_ == EvaluationSnapshotStatus.CLOSED
            case EvaluationSnapshotStatus.ACTIVE:
                match next_:
                    case EvaluationSnapshotStatus.SUSPENDED:
                        return True
                return False
            case EvaluationSnapshotStatus.SUSPENDED:
                return next_ == EvaluationSnapshotStatus.CLOSED
        return False

    def move_to(self, next_: EvaluationSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'evaluation snapshot'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.starts_at) * float(self.expires_at), 2)

    def copy(self) -> EvaluationSnapshot:
        return EvaluationSnapshot(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            expires_at=self.expires_at,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_evaluation_snapshot(code: str, label: str) -> EvaluationSnapshot:
    """Starts a evaluation snapshot in status draft."""
    return EvaluationSnapshot(
        code=code,
        label=label,
        starts_at=0,
        expires_at=0,
        model_id="",
        status=EvaluationSnapshotStatus.DRAFT,
    )


class EvaluationSnapshotRule(Protocol):
    """A rule a evaluation snapshot must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationSnapshot) -> list[str]: ...


@dataclass
class EvaluationSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationSnapshotModelIdLengthRule:
    max_length: int

    def check(self, item: EvaluationSnapshot) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationSnapshotValidator:
    """Runs every rule of a evaluation snapshot."""

    rules: list[EvaluationSnapshotRule]

    def validate(self, item: EvaluationSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_snapshot_validator() -> EvaluationSnapshotValidator:
    return EvaluationSnapshotValidator(
        rules=[EvaluationSnapshotCodeLengthRule(max_length=120), EvaluationSnapshotModelIdLengthRule(max_length=3600), EvaluationSnapshotCodePrefixRule(prefix="X")],
    )


class EvaluationSnapshotStore(Protocol):
    """Keeps evaluation snapshots by code."""

    def find(self, code: str) -> EvaluationSnapshot | None: ...

    def save(self, item: EvaluationSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationSnapshot]: ...


@dataclass
class MemoryEvaluationSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationSnapshot]
    order: list[str]

    def find(self, code: str) -> EvaluationSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationSnapshot) -> None:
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

    def list(self) -> list[EvaluationSnapshot]:
        out: list[EvaluationSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_snapshot_store() -> EvaluationSnapshotStore:
    return MemoryEvaluationSnapshotStore(items={}, order=[])


@dataclass
class CachedEvaluationSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationSnapshotStore
    entries: dict[str, EvaluationSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationSnapshot]:
        return self.inner.list()


def new_cached_evaluation_snapshot_store(
    inner: MemoryEvaluationSnapshotStore,
    ttl: int,
    clock: Clock,
) -> EvaluationSnapshotStore:
    return CachedEvaluationSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationSnapshotQuery:
    """Selects evaluation snapshots. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationSnapshot]) -> list[EvaluationSnapshot]:
        matched: list[EvaluationSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_snapshots(
    store: EvaluationSnapshotStore,
    query: EvaluationSnapshotQuery,
) -> list[EvaluationSnapshot]:
    return query.apply(store.list())


class EvaluationSnapshotAdjuster(Protocol):
    """One step of the evaluation snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationSnapshot, value: float) -> float: ...


@dataclass
class LabelEvaluationSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: EvaluationSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentEvaluationSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: EvaluationSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingEvaluationSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class EvaluationSnapshotEngine:
    """Runs the evaluation snapshot steps in order and keeps a trace of each."""

    steps: list[EvaluationSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationSnapshot) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_snapshot_engine() -> EvaluationSnapshotEngine:
    return EvaluationSnapshotEngine(
        steps=[LabelEvaluationSnapshotAdjuster(factors={"south": 1.02}), PercentEvaluationSnapshotAdjuster(percent=-5.9), RoundingEvaluationSnapshotAdjuster(step=1.0)],
        trace=[],
        floor=2.0,
        ceiling=83113.8,
    )


@dataclass
class EvaluationSnapshotView:
    """How screens and exports show a evaluation snapshot."""

    code_text: str
    label: str
    starts_at: str
    expires_at: str
    model_id: str
    status_label: str


def to_evaluation_snapshot_view(item: EvaluationSnapshot) -> EvaluationSnapshotView:
    return EvaluationSnapshotView(
        code_text=truncate(item.code, 80),
        label=truncate(item.label, 40),
        starts_at=str(item.starts_at),
        expires_at=str(item.expires_at),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_snapshot_views(items: list[EvaluationSnapshot]) -> list[EvaluationSnapshotView]:
    views: list[EvaluationSnapshotView] = []
    for item in items:
        views.append(to_evaluation_snapshot_view(item))
    return views


def sum_evaluation_snapshot_view(view: EvaluationSnapshotView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_starts_at) + float(parsed_expires_at)


@dataclass
class EvaluationSnapshotService:
    """Moves evaluation snapshots through their life cycle and keeps a journal of what it did."""

    store: EvaluationSnapshotStore
    validator: EvaluationSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationSnapshotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationSnapshotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation snapshot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_evaluation_snapshot_service(store: EvaluationSnapshotStore, clock: Clock) -> EvaluationSnapshotService:
    return EvaluationSnapshotService(
        store=store,
        validator=default_evaluation_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_snapshot_engine(),
    )


def normalize_evaluation_snapshot_code(code: str) -> str:
    """Puts a evaluation snapshot code in its canonical ES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ES-"):
        return clean
    return f"ES-{clean.replace(' ', '-')}"


def evaluation_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_evaluation_snapshot(score: float) -> str:
    """Names the band a evaluation snapshot score falls in."""
    if score < 11.1:
        return "critical"
    if score < 25.5:
        return "elevated"
    return "low"


def evaluation_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
