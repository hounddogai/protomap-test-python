"""Lenient check run checkpoints: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class LenientCheckRunCheckpointStatus(StrEnum):
    """Where a lenient check run checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientCheckRunCheckpoint:
    """A lenient check run checkpoint as the check run team keeps it."""

    code: str
    label: str
    bytes_scanned: int
    ratio: float
    margin: float
    created_at: int
    amount: float
    description: str
    threshold: float
    status: LenientCheckRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCheckRunCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCheckRunCheckpointStatus) -> bool:
        match self.status:
            case LenientCheckRunCheckpointStatus.CREATED:
                return next_ == LenientCheckRunCheckpointStatus.VALIDATED
            case LenientCheckRunCheckpointStatus.VALIDATED:
                match next_:
                    case LenientCheckRunCheckpointStatus.PUBLISHED | LenientCheckRunCheckpointStatus.RETIRED:
                        return True
                return False
            case LenientCheckRunCheckpointStatus.PUBLISHED:
                return next_ == LenientCheckRunCheckpointStatus.RETIRED
        return False

    def move_to(self, next_: LenientCheckRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient check run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(float(self.created_at) * self.margin, 2)

    def copy(self) -> LenientCheckRunCheckpoint:
        return LenientCheckRunCheckpoint(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            ratio=self.ratio,
            margin=self.margin,
            created_at=self.created_at,
            amount=self.amount,
            description=self.description,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_check_run_checkpoint(code: str, label: str) -> LenientCheckRunCheckpoint:
    """Starts a lenient check run checkpoint in status created."""
    return LenientCheckRunCheckpoint(
        code=code,
        label=label,
        bytes_scanned=0,
        ratio=0.0,
        margin=0.0,
        created_at=0,
        amount=0.0,
        description="",
        threshold=0.0,
        status=LenientCheckRunCheckpointStatus.CREATED,
    )


class LenientCheckRunCheckpointRule(Protocol):
    """A rule a lenient check run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: LenientCheckRunCheckpoint) -> list[str]: ...


@dataclass
class LenientCheckRunCheckpointAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: LenientCheckRunCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is too long"]
        return []


@dataclass
class LenientCheckRunCheckpointRequiredDescriptionRule:
    message: str

    def check(self, item: LenientCheckRunCheckpoint) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCheckRunCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: LenientCheckRunCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientCheckRunCheckpointMarginRangeRule:
    min: float
    max: float

    def check(self, item: LenientCheckRunCheckpoint) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCheckRunCheckpointValidator:
    """Runs every rule of a lenient check run checkpoint."""

    rules: list[LenientCheckRunCheckpointRule]

    def validate(self, item: LenientCheckRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCheckRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCheckRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_check_run_checkpoint_validator() -> LenientCheckRunCheckpointValidator:
    return LenientCheckRunCheckpointValidator(
        rules=[LenientCheckRunCheckpointAllowedDescriptionRule(allowed=["primary", "adaptive", "regional"]), LenientCheckRunCheckpointRequiredDescriptionRule(message="lenient check run checkpoint needs this field"), LenientCheckRunCheckpointCodePrefixRule(prefix="ACM"), LenientCheckRunCheckpointMarginRangeRule(min=7.7, max=3092.7)],
    )


class LenientCheckRunCheckpointStore(Protocol):
    """Keeps lenient check run checkpoints by code."""

    def find(self, code: str) -> LenientCheckRunCheckpoint | None: ...

    def save(self, item: LenientCheckRunCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCheckRunCheckpoint]: ...


@dataclass
class MemoryLenientCheckRunCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCheckRunCheckpoint]
    order: list[str]

    def find(self, code: str) -> LenientCheckRunCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCheckRunCheckpoint) -> None:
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

    def list(self) -> list[LenientCheckRunCheckpoint]:
        out: list[LenientCheckRunCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_check_run_checkpoint_store() -> LenientCheckRunCheckpointStore:
    return MemoryLenientCheckRunCheckpointStore(items={}, order=[])


@dataclass
class CachedLenientCheckRunCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCheckRunCheckpointStore
    entries: dict[str, LenientCheckRunCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCheckRunCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCheckRunCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCheckRunCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCheckRunCheckpoint]:
        return self.inner.list()


def new_cached_lenient_check_run_checkpoint_store(
    inner: MemoryLenientCheckRunCheckpointStore,
    ttl: int,
    clock: Clock,
) -> LenientCheckRunCheckpointStore:
    return CachedLenientCheckRunCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCheckRunCheckpointQuery:
    """Selects lenient check run checkpoints. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCheckRunCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCheckRunCheckpoint]) -> list[LenientCheckRunCheckpoint]:
        matched: list[LenientCheckRunCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_check_run_checkpoints(
    store: LenientCheckRunCheckpointStore,
    query: LenientCheckRunCheckpointQuery,
) -> list[LenientCheckRunCheckpoint]:
    return query.apply(store.list())


class LenientCheckRunCheckpointAdjuster(Protocol):
    """One step of the lenient check run checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCheckRunCheckpoint, value: float) -> float: ...


@dataclass
class TieredLenientCheckRunCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientCheckRunCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLenientCheckRunCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientCheckRunCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientCheckRunCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientCheckRunCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientCheckRunCheckpointEngine:
    """Runs the lenient check run checkpoint steps in order and keeps a trace of each."""

    steps: list[LenientCheckRunCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientCheckRunCheckpoint) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientCheckRunCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_check_run_checkpoint_engine() -> LenientCheckRunCheckpointEngine:
    return LenientCheckRunCheckpointEngine(
        steps=[TieredLenientCheckRunCheckpointAdjuster(bounds=[661.0, 1991.0, 3786.0, 7663.0], rates=[1.15, 0.94, 0.91, 1.17]), PercentLenientCheckRunCheckpointAdjuster(percent=-21.9), CapLenientCheckRunCheckpointAdjuster(cap=33383.0)],
        trace=[],
        floor=4.4,
        ceiling=80480.0,
    )


@dataclass
class LenientCheckRunCheckpointManager:
    """Moves lenient check run checkpoints through their life cycle and keeps a journal of what it did."""

    store: LenientCheckRunCheckpointStore
    validator: LenientCheckRunCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: LenientCheckRunCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient check run checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCheckRunCheckpointStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient check run checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCheckRunCheckpointStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient check run checkpoint {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_lenient_check_run_checkpoint_manager(
    store: LenientCheckRunCheckpointStore,
    clock: Clock,
) -> LenientCheckRunCheckpointManager:
    return LenientCheckRunCheckpointManager(
        store=store,
        validator=default_lenient_check_run_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_check_run_checkpoint_engine(),
    )


def lenient_check_run_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_lenient_check_run_checkpoint(score: float) -> str:
    """Names the band a lenient check run checkpoint score falls in."""
    if score < 83.8:
        return "low"
    if score < 94.1:
        return "minimal"
    return "critical"


def lenient_check_run_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_lenient_check_run_checkpoint_code(code: str) -> str:
    """Puts a lenient check run checkpoint code in its canonical LCRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCRC-"):
        return clean
    return f"LCRC-{clean.replace(' ', '-')}"
