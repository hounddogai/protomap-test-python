"""Lenient join path mappings: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientJoinPathMappingStatus(StrEnum):
    """Where a lenient join path mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientJoinPathMapping:
    """One lenient join path mapping, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    partition: str
    model_id: str
    ratio: float
    source: str
    checksum: str
    ends_at: int
    status: LenientJoinPathMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientJoinPathMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientJoinPathMappingStatus) -> bool:
        match self.status:
            case LenientJoinPathMappingStatus.DRAFT:
                return next_ == LenientJoinPathMappingStatus.PENDING or next_ == LenientJoinPathMappingStatus.ACTIVE
            case LenientJoinPathMappingStatus.PENDING:
                match next_:
                    case LenientJoinPathMappingStatus.ACTIVE:
                        return True
                return False
            case LenientJoinPathMappingStatus.ACTIVE:
                match next_:
                    case LenientJoinPathMappingStatus.CLOSED:
                        return True
                return False
            case LenientJoinPathMappingStatus.SUSPENDED:
                return next_ == LenientJoinPathMappingStatus.CLOSED
        return False

    def move_to(self, next_: LenientJoinPathMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient join path mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(self.ratio * float(self.ends_at), 2)

    def copy(self) -> LenientJoinPathMapping:
        return LenientJoinPathMapping(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            partition=self.partition,
            model_id=self.model_id,
            ratio=self.ratio,
            source=self.source,
            checksum=self.checksum,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_join_path_mapping(code: str, title: str) -> LenientJoinPathMapping:
    """Starts a lenient join path mapping in status draft."""
    return LenientJoinPathMapping(
        code=code,
        title=title,
        dataset_id="",
        partition="",
        model_id="",
        ratio=0.0,
        source="",
        checksum="",
        ends_at=0,
        status=LenientJoinPathMappingStatus.DRAFT,
    )


class LenientJoinPathMappingRule(Protocol):
    """A rule a lenient join path mapping must pass. Check returns its problems, or none."""

    def check(self, item: LenientJoinPathMapping) -> list[str]: ...


@dataclass
class LenientJoinPathMappingRequiredDatasetIdRule:
    message: str

    def check(self, item: LenientJoinPathMapping) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientJoinPathMappingPartitionLengthRule:
    max_length: int

    def check(self, item: LenientJoinPathMapping) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientJoinPathMappingRequiredTitleRule:
    message: str

    def check(self, item: LenientJoinPathMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientJoinPathMappingDatasetIdLengthRule:
    max_length: int

    def check(self, item: LenientJoinPathMapping) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientJoinPathMappingValidator:
    """Runs every rule of a lenient join path mapping."""

    rules: list[LenientJoinPathMappingRule]

    def validate(self, item: LenientJoinPathMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientJoinPathMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientJoinPathMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_join_path_mapping_validator() -> LenientJoinPathMappingValidator:
    return LenientJoinPathMappingValidator(
        rules=[LenientJoinPathMappingRequiredDatasetIdRule(message="lenient join path mapping needs this field"), LenientJoinPathMappingPartitionLengthRule(max_length=64), LenientJoinPathMappingRequiredTitleRule(message="lenient join path mapping needs this field"), LenientJoinPathMappingDatasetIdLengthRule(max_length=3600)],
    )


class LenientJoinPathMappingStore(Protocol):
    """Keeps lenient join path mappings by code."""

    def find(self, code: str) -> LenientJoinPathMapping | None: ...

    def save(self, item: LenientJoinPathMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientJoinPathMapping]: ...


@dataclass
class MemoryLenientJoinPathMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientJoinPathMapping]
    order: list[str]

    def find(self, code: str) -> LenientJoinPathMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientJoinPathMapping) -> None:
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

    def list(self) -> list[LenientJoinPathMapping]:
        out: list[LenientJoinPathMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_join_path_mapping_store() -> LenientJoinPathMappingStore:
    return MemoryLenientJoinPathMappingStore(items={}, order=[])


@dataclass
class CachedLenientJoinPathMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientJoinPathMappingStore
    entries: dict[str, LenientJoinPathMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientJoinPathMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientJoinPathMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientJoinPathMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientJoinPathMapping]:
        return self.inner.list()


def new_cached_lenient_join_path_mapping_store(
    inner: MemoryLenientJoinPathMappingStore,
    ttl: int,
    clock: Clock,
) -> LenientJoinPathMappingStore:
    return CachedLenientJoinPathMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientJoinPathMappingQuery:
    """Selects lenient join path mappings. Empty fields match all."""

    source: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientJoinPathMapping) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientJoinPathMapping]) -> list[LenientJoinPathMapping]:
        matched: list[LenientJoinPathMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_join_path_mappings(
    store: LenientJoinPathMappingStore,
    query: LenientJoinPathMappingQuery,
) -> list[LenientJoinPathMapping]:
    return query.apply(store.list())


class LenientJoinPathMappingModifier(Protocol):
    """One step of the lenient join path mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientJoinPathMapping, value: float) -> float: ...


@dataclass
class CapLenientJoinPathMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientJoinPathMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLenientJoinPathMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientJoinPathMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLenientJoinPathMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientJoinPathMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientJoinPathMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientJoinPathMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientJoinPathMappingEngine:
    """Runs the lenient join path mapping steps in order and keeps a trace of each."""

    steps: list[LenientJoinPathMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientJoinPathMapping) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientJoinPathMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_join_path_mapping_engine(flags: Registry) -> LenientJoinPathMappingEngine:
    return LenientJoinPathMappingEngine(
        steps=[CapLenientJoinPathMappingAdjuster(cap=32325.0), PercentLenientJoinPathMappingAdjuster(percent=19.6), FlaggedLenientJoinPathMappingAdjuster(flags=flags, flag="lenient-join-path-mapping-scheduled", percent=2.0), MinimumLenientJoinPathMappingAdjuster(minimum=19.2)],
        trace=[],
        floor=1.8,
        ceiling=47248.2,
    )


@dataclass
class LenientJoinPathMappingView:
    """How screens and exports show a lenient join path mapping."""

    code: str
    title: str
    dataset_id: str
    partition: str
    model_id_text: str
    ratio: str
    source: str
    checksum: str
    ends_at: str
    status_label: str


def to_lenient_join_path_mapping_view(item: LenientJoinPathMapping) -> LenientJoinPathMappingView:
    return LenientJoinPathMappingView(
        code=truncate(item.code, 64),
        title=item.title,
        dataset_id=truncate(item.dataset_id, 64),
        partition=item.partition,
        model_id_text=item.model_id,
        ratio=format(item.ratio, ".2f"),
        source=item.source,
        checksum=truncate(item.checksum, 40),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_join_path_mapping_views(items: list[LenientJoinPathMapping]) -> list[LenientJoinPathMappingView]:
    views: list[LenientJoinPathMappingView] = []
    for item in items:
        views.append(to_lenient_join_path_mapping_view(item))
    return views


def sum_lenient_join_path_mapping_view(view: LenientJoinPathMappingView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_ends_at = int(view.ends_at)
    return parsed_ratio + float(parsed_ends_at)


@dataclass
class LenientJoinPathMappingManager:
    """Moves lenient join path mappings through their life cycle and keeps a journal of what it did."""

    store: LenientJoinPathMappingStore
    validator: LenientJoinPathMappingValidator
    clock: Clock
    journal: list[str]
    engine: LenientJoinPathMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient join path mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientJoinPathMappingStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient join path mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientJoinPathMappingStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient join path mapping {code} not found")
        result = self.engine.run(item)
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


def new_lenient_join_path_mapping_manager(
    store: LenientJoinPathMappingStore,
    clock: Clock,
    flags: Registry,
) -> LenientJoinPathMappingManager:
    return LenientJoinPathMappingManager(
        store=store,
        validator=default_lenient_join_path_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_join_path_mapping_engine(flags),
    )


def lenient_join_path_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_lenient_join_path_mapping(score: float) -> str:
    """Names the band a lenient join path mapping score falls in."""
    if score < 45.6:
        return "elevated"
    if score < 47.8:
        return "medium"
    return "ok"


def probe_lenient_join_path_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-join-path-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
