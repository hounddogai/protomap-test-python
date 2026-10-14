"""Lenient audit checkpoints: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.preference.masking_rule_preference import MaskingRulePreference
from acme_data.domains.governance.masking_rule.preference.masking_rule_window import masking_rule_window_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LenientAuditCheckpointStatus(StrEnum):
    """Where a lenient audit checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientAuditCheckpoint:
    """A lenient audit checkpoint. Its code is unique within a tenant."""

    code: str
    title: str
    null_ratio: float
    floor_value: float
    sample_rate: float
    freshness_hours: int
    status: LenientAuditCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAuditCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientAuditCheckpointStatus) -> bool:
        match self.status:
            case LenientAuditCheckpointStatus.IDLE:
                match next_:
                    case LenientAuditCheckpointStatus.WARMING | LenientAuditCheckpointStatus.STOPPED:
                        return True
                return False
            case LenientAuditCheckpointStatus.WARMING:
                match next_:
                    case LenientAuditCheckpointStatus.READY:
                        return True
                return False
            case LenientAuditCheckpointStatus.READY:
                match next_:
                    case LenientAuditCheckpointStatus.DRAINING:
                        return True
                return False
            case LenientAuditCheckpointStatus.DRAINING:
                match next_:
                    case LenientAuditCheckpointStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientAuditCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient audit checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient audit checkpoint'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.null_ratio + self.sample_rate, 2)

    def copy(self) -> LenientAuditCheckpoint:
        return LenientAuditCheckpoint(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            floor_value=self.floor_value,
            sample_rate=self.sample_rate,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_audit_checkpoint(code: str, title: str) -> LenientAuditCheckpoint:
    """Starts a lenient audit checkpoint in status idle."""
    return LenientAuditCheckpoint(
        code=code,
        title=title,
        null_ratio=0.0,
        floor_value=0.0,
        sample_rate=0.0,
        freshness_hours=0,
        status=LenientAuditCheckpointStatus.IDLE,
    )


class LenientAuditCheckpointRule(Protocol):
    """A rule a lenient audit checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: LenientAuditCheckpoint) -> list[str]: ...


@dataclass
class LenientAuditCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientAuditCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class LenientAuditCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: LenientAuditCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAuditCheckpointNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientAuditCheckpoint) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAuditCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: LenientAuditCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientAuditCheckpointSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: LenientAuditCheckpoint) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAuditCheckpointValidator:
    """Runs every rule of a lenient audit checkpoint."""

    rules: list[LenientAuditCheckpointRule]

    def validate(self, item: LenientAuditCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientAuditCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAuditCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_audit_checkpoint_validator() -> LenientAuditCheckpointValidator:
    return LenientAuditCheckpointValidator(
        rules=[LenientAuditCheckpointAllowedCodeRule(allowed=[]), LenientAuditCheckpointTitleLengthRule(max_length=255), LenientAuditCheckpointNullRatioRangeRule(min=2.4, max=1568.4), LenientAuditCheckpointCodePrefixRule(prefix="X"), LenientAuditCheckpointSampleRateRangeRule(min=7.2, max=1715.0)],
    )


class LenientAuditCheckpointStore(Protocol):
    """Keeps lenient audit checkpoints by code."""

    def find(self, code: str) -> LenientAuditCheckpoint | None: ...

    def save(self, item: LenientAuditCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientAuditCheckpoint]: ...


@dataclass
class MemoryLenientAuditCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientAuditCheckpoint]
    order: list[str]

    def find(self, code: str) -> LenientAuditCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientAuditCheckpoint) -> None:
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

    def list(self) -> list[LenientAuditCheckpoint]:
        out: list[LenientAuditCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_audit_checkpoint_store() -> LenientAuditCheckpointStore:
    return MemoryLenientAuditCheckpointStore(items={}, order=[])


@dataclass
class CachedLenientAuditCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientAuditCheckpointStore
    entries: dict[str, LenientAuditCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientAuditCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientAuditCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientAuditCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientAuditCheckpoint]:
        return self.inner.list()


def new_cached_lenient_audit_checkpoint_store(
    inner: MemoryLenientAuditCheckpointStore,
    ttl: int,
    clock: Clock,
) -> LenientAuditCheckpointStore:
    return CachedLenientAuditCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientAuditCheckpointQuery:
    """Selects lenient audit checkpoints. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientAuditCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientAuditCheckpoint]) -> list[LenientAuditCheckpoint]:
        matched: list[LenientAuditCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_audit_checkpoints(
    store: LenientAuditCheckpointStore,
    query: LenientAuditCheckpointQuery,
) -> list[LenientAuditCheckpoint]:
    return query.apply(store.list())


class LenientAuditCheckpointFactor(Protocol):
    """One step of the lenient audit checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAuditCheckpoint, value: float) -> float: ...


@dataclass
class LenientAuditCheckpointFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: LenientAuditCheckpoint, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentLenientAuditCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAuditCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientAuditCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientAuditCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientAuditCheckpointEngine:
    """Runs the lenient audit checkpoint steps in order and keeps a trace of each."""

    steps: list[LenientAuditCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientAuditCheckpoint) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[LenientAuditCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_audit_checkpoint_engine() -> LenientAuditCheckpointEngine:
    return LenientAuditCheckpointEngine(
        steps=[LenientAuditCheckpointFloorValueOffsetAdjuster(weight=1.45), PercentLenientAuditCheckpointAdjuster(percent=9.8), MinimumLenientAuditCheckpointAdjuster(minimum=3.6)],
        trace=[],
        floor=0.6,
        ceiling=5366.0,
    )


@dataclass
class LenientAuditCheckpointDesk:
    """Moves lenient audit checkpoints through their life cycle and keeps a journal of what it did."""

    store: LenientAuditCheckpointStore
    validator: LenientAuditCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: LenientAuditCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientAuditCheckpointStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientAuditCheckpointStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit checkpoint {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_lenient_audit_checkpoint_desk(
    store: LenientAuditCheckpointStore,
    clock: Clock,
) -> LenientAuditCheckpointDesk:
    return LenientAuditCheckpointDesk(
        store=store,
        validator=default_lenient_audit_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_audit_checkpoint_engine(),
    )


def lenient_audit_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def lenient_audit_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_audit_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_masking_rule_preferences_for_checkpoint(items: list[MaskingRulePreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_audit_checkpoints_from_preference(
    items: list[MaskingRulePreference],
) -> list[LenientAuditCheckpoint]:
    out: list[LenientAuditCheckpoint] = []
    for item in items:
        derived = new_lenient_audit_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_lenient_audit_checkpoint(item: LenientAuditCheckpoint) -> str:
    return masking_rule_window_bucket(item.adjusted_value())
