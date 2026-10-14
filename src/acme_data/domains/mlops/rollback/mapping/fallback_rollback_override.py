"""Fallback rollback overrides: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackRollbackOverrideStatus(StrEnum):
    """Where a fallback rollback override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackRollbackOverride:
    """The record of a fallback rollback override and its current status."""

    code: str
    label: str
    archived: bool
    window_days: int
    bytes_scanned: int
    status: FallbackRollbackOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRollbackOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackRollbackOverrideStatus) -> bool:
        match self.status:
            case FallbackRollbackOverrideStatus.REQUESTED:
                match next_:
                    case FallbackRollbackOverrideStatus.GRANTED:
                        return True
                return False
            case FallbackRollbackOverrideStatus.GRANTED:
                return next_ == FallbackRollbackOverrideStatus.REVOKED or next_ == FallbackRollbackOverrideStatus.EXPIRED
            case FallbackRollbackOverrideStatus.REVOKED:
                match next_:
                    case FallbackRollbackOverrideStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackRollbackOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rollback override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.window_days) - float(self.bytes_scanned), 2)

    def copy(self) -> FallbackRollbackOverride:
        return FallbackRollbackOverride(
            code=self.code,
            label=self.label,
            archived=self.archived,
            window_days=self.window_days,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_rollback_override(code: str, label: str) -> FallbackRollbackOverride:
    """Starts a fallback rollback override in status requested."""
    return FallbackRollbackOverride(
        code=code,
        label=label,
        archived=False,
        window_days=0,
        bytes_scanned=0,
        status=FallbackRollbackOverrideStatus.REQUESTED,
    )


class FallbackRollbackOverrideRule(Protocol):
    """A rule a fallback rollback override must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRollbackOverride) -> list[str]: ...


@dataclass
class FallbackRollbackOverrideWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRollbackOverride) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackRollbackOverrideCodeLengthRule:
    max_length: int

    def check(self, item: FallbackRollbackOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRollbackOverrideArchivedGuardRule:
    limit: int

    def check(self, item: FallbackRollbackOverride) -> list[str]:
        if item.archived and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while archived"]
        return []


@dataclass
class FallbackRollbackOverrideBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRollbackOverride) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackRollbackOverrideValidator:
    """Runs every rule of a fallback rollback override."""

    rules: list[FallbackRollbackOverrideRule]

    def validate(self, item: FallbackRollbackOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackRollbackOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRollbackOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rollback_override_validator() -> FallbackRollbackOverrideValidator:
    return FallbackRollbackOverrideValidator(
        rules=[FallbackRollbackOverrideWindowDaysRangeRule(min=16, max=80), FallbackRollbackOverrideCodeLengthRule(max_length=86400), FallbackRollbackOverrideArchivedGuardRule(limit=3600), FallbackRollbackOverrideBytesScannedRangeRule(min=16, max=255)],
    )


class FallbackRollbackOverrideStore(Protocol):
    """Keeps fallback rollback overrides by code."""

    def find(self, code: str) -> FallbackRollbackOverride | None: ...

    def save(self, item: FallbackRollbackOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRollbackOverride]: ...


@dataclass
class MemoryFallbackRollbackOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRollbackOverride]
    order: list[str]

    def find(self, code: str) -> FallbackRollbackOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRollbackOverride) -> None:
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

    def list(self) -> list[FallbackRollbackOverride]:
        out: list[FallbackRollbackOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_rollback_override_store() -> FallbackRollbackOverrideStore:
    return MemoryFallbackRollbackOverrideStore(items={}, order=[])


@dataclass
class CachedFallbackRollbackOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRollbackOverrideStore
    entries: dict[str, FallbackRollbackOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRollbackOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRollbackOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRollbackOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRollbackOverride]:
        return self.inner.list()


def new_cached_fallback_rollback_override_store(
    inner: MemoryFallbackRollbackOverrideStore,
    ttl: int,
    clock: Clock,
) -> FallbackRollbackOverrideStore:
    return CachedFallbackRollbackOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRollbackOverrideQuery:
    """Selects fallback rollback overrides. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRollbackOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRollbackOverride]) -> list[FallbackRollbackOverride]:
        matched: list[FallbackRollbackOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_rollback_overrides(
    store: FallbackRollbackOverrideStore,
    query: FallbackRollbackOverrideQuery,
) -> list[FallbackRollbackOverride]:
    return query.apply(store.list())


class FallbackRollbackOverrideFactor(Protocol):
    """One step of the fallback rollback override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRollbackOverride, value: float) -> float: ...


@dataclass
class RoundingFallbackRollbackOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackRollbackOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFallbackRollbackOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackRollbackOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFallbackRollbackOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackRollbackOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackRollbackOverrideWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: FallbackRollbackOverride, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FallbackRollbackOverrideEngine:
    """Runs the fallback rollback override steps in order and keeps a trace of each."""

    steps: list[FallbackRollbackOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackRollbackOverride) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackRollbackOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_rollback_override_engine(flags: Registry) -> FallbackRollbackOverrideEngine:
    return FallbackRollbackOverrideEngine(
        steps=[RoundingFallbackRollbackOverrideAdjuster(step=1.0), FlaggedFallbackRollbackOverrideAdjuster(flags=flags, flag="fallback-rollback-override-fallback", percent=-4.4), PercentFallbackRollbackOverrideAdjuster(percent=13.2), FallbackRollbackOverrideWindowDaysOffsetAdjuster(weight=1.23)],
        trace=[],
        floor=0.8,
        ceiling=43855.5,
    )


@dataclass
class FallbackRollbackOverrideWorkflow:
    """Moves fallback rollback overrides through their life cycle and keeps a journal of what it did."""

    store: FallbackRollbackOverrideStore
    validator: FallbackRollbackOverrideValidator
    clock: Clock
    journal: list[str]
    engine: FallbackRollbackOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rollback override {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackRollbackOverrideStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rollback override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackRollbackOverrideStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rollback override {code} not found")
        result = self.engine.run(item)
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


def new_fallback_rollback_override_workflow(
    store: FallbackRollbackOverrideStore,
    clock: Clock,
    flags: Registry,
) -> FallbackRollbackOverrideWorkflow:
    return FallbackRollbackOverrideWorkflow(
        store=store,
        validator=default_fallback_rollback_override_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_rollback_override_engine(flags),
    )


def fallback_rollback_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_rollback_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_rollback_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def fallback_rollback_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
