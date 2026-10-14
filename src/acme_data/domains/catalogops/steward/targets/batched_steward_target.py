"""Batched steward targets: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BatchedStewardTargetStatus(StrEnum):
    """Where a batched steward target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedStewardTarget:
    """One batched steward target, with what the planners need to act on it."""

    code: str
    name: str
    attributes: dict[str, str]
    drift: float
    external_ref: str
    status: BatchedStewardTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedStewardTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedStewardTargetStatus) -> bool:
        match self.status:
            case BatchedStewardTargetStatus.OPEN:
                return next_ == BatchedStewardTargetStatus.IN_REVIEW or next_ == BatchedStewardTargetStatus.RESOLVED
            case BatchedStewardTargetStatus.IN_REVIEW:
                return next_ == BatchedStewardTargetStatus.RESOLVED
            case BatchedStewardTargetStatus.RESOLVED:
                match next_:
                    case BatchedStewardTargetStatus.REOPENED | BatchedStewardTargetStatus.ARCHIVED:
                        return True
                return False
            case BatchedStewardTargetStatus.REOPENED:
                match next_:
                    case BatchedStewardTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedStewardTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched steward target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> BatchedStewardTarget:
        return BatchedStewardTarget(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            drift=self.drift,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_steward_target(code: str, name: str) -> BatchedStewardTarget:
    """Starts a batched steward target in status open."""
    return BatchedStewardTarget(
        code=code,
        name=name,
        attributes={},
        drift=0.0,
        external_ref="",
        status=BatchedStewardTargetStatus.OPEN,
    )


class BatchedStewardTargetRule(Protocol):
    """A rule a batched steward target must pass. Check returns its problems, or none."""

    def check(self, item: BatchedStewardTarget) -> list[str]: ...


@dataclass
class BatchedStewardTargetCodePrefixRule:
    prefix: str

    def check(self, item: BatchedStewardTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedStewardTargetRequiredCodeRule:
    message: str

    def check(self, item: BatchedStewardTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedStewardTargetExternalRefLengthRule:
    max_length: int

    def check(self, item: BatchedStewardTarget) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStewardTargetValidator:
    """Runs every rule of a batched steward target."""

    rules: list[BatchedStewardTargetRule]

    def validate(self, item: BatchedStewardTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedStewardTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedStewardTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_steward_target_validator() -> BatchedStewardTargetValidator:
    return BatchedStewardTargetValidator(
        rules=[BatchedStewardTargetCodePrefixRule(prefix="ACM"), BatchedStewardTargetRequiredCodeRule(message="batched steward target needs this field"), BatchedStewardTargetExternalRefLengthRule(max_length=120)],
    )


class BatchedStewardTargetStore(Protocol):
    """Keeps batched steward targets by code."""

    def find(self, code: str) -> BatchedStewardTarget | None: ...

    def save(self, item: BatchedStewardTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedStewardTarget]: ...


@dataclass
class MemoryBatchedStewardTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedStewardTarget]
    order: list[str]

    def find(self, code: str) -> BatchedStewardTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedStewardTarget) -> None:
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

    def list(self) -> list[BatchedStewardTarget]:
        out: list[BatchedStewardTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_steward_target_store() -> BatchedStewardTargetStore:
    return MemoryBatchedStewardTargetStore(items={}, order=[])


@dataclass
class CachedBatchedStewardTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedStewardTargetStore
    entries: dict[str, BatchedStewardTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedStewardTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedStewardTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedStewardTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedStewardTarget]:
        return self.inner.list()


def new_cached_batched_steward_target_store(
    inner: MemoryBatchedStewardTargetStore,
    ttl: int,
    clock: Clock,
) -> BatchedStewardTargetStore:
    return CachedBatchedStewardTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedStewardTargetQuery:
    """Selects batched steward targets. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedStewardTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedStewardTarget]) -> list[BatchedStewardTarget]:
        matched: list[BatchedStewardTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_steward_targets(
    store: BatchedStewardTargetStore,
    query: BatchedStewardTargetQuery,
) -> list[BatchedStewardTarget]:
    return query.apply(store.list())


class BatchedStewardTargetModifier(Protocol):
    """One step of the batched steward target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedStewardTarget, value: float) -> float: ...


@dataclass
class NameBatchedStewardTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedStewardTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumBatchedStewardTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedStewardTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBatchedStewardTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedStewardTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedStewardTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedStewardTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedStewardTargetDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: BatchedStewardTarget, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FlaggedBatchedStewardTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedStewardTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedStewardTargetEngine:
    """Runs the batched steward target steps in order and keeps a trace of each."""

    steps: list[BatchedStewardTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedStewardTarget) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[BatchedStewardTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_steward_target_engine(flags: Registry) -> BatchedStewardTargetEngine:
    return BatchedStewardTargetEngine(
        steps=[NameBatchedStewardTargetAdjuster(factors={"central": 1.2}), MinimumBatchedStewardTargetAdjuster(minimum=39.2), CapBatchedStewardTargetAdjuster(cap=49976.0), RoundingBatchedStewardTargetAdjuster(step=5.0), BatchedStewardTargetDriftOffsetAdjuster(weight=0.54), FlaggedBatchedStewardTargetAdjuster(flags=flags, flag="batched-steward-target-primary", percent=-5.2)],
        trace=[],
        floor=0.7,
        ceiling=41275.3,
    )


@dataclass
class BatchedStewardTargetCoordinator:
    """Moves batched steward targets through their life cycle and keeps a journal of what it did."""

    store: BatchedStewardTargetStore
    validator: BatchedStewardTargetValidator
    clock: Clock
    journal: list[str]
    engine: BatchedStewardTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched steward target {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedStewardTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched steward target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedStewardTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched steward target {code} not found")
        result = self.engine.price(item)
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


def new_batched_steward_target_coordinator(
    store: BatchedStewardTargetStore,
    clock: Clock,
    flags: Registry,
) -> BatchedStewardTargetCoordinator:
    return BatchedStewardTargetCoordinator(
        store=store,
        validator=default_batched_steward_target_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_steward_target_engine(flags),
    )


def merge_batched_steward_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_batched_steward_target_code(code: str) -> str:
    """Puts a batched steward target code in its canonical BST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BST-"):
        return clean
    return f"BST-{clean.replace(' ', '-')}"
