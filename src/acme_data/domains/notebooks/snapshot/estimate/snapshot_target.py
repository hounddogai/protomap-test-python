"""Snapshot targets: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SnapshotTargetStatus(StrEnum):
    """Where a snapshot target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SnapshotTarget:
    """A snapshot target as the snapshot team keeps it."""

    code: str
    label: str
    model_id: str
    batch_size: int
    summary: str
    status: SnapshotTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SnapshotTargetStatus) -> bool:
        match self.status:
            case SnapshotTargetStatus.PROPOSED:
                return next_ == SnapshotTargetStatus.REJECTED
            case SnapshotTargetStatus.APPROVED:
                match next_:
                    case SnapshotTargetStatus.REJECTED:
                        return True
                return False
            case SnapshotTargetStatus.REJECTED:
                return next_ == SnapshotTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: SnapshotTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> SnapshotTarget:
        return SnapshotTarget(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            batch_size=self.batch_size,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_snapshot_target(code: str, label: str) -> SnapshotTarget:
    """Starts a snapshot target in status proposed."""
    return SnapshotTarget(
        code=code,
        label=label,
        model_id="",
        batch_size=0,
        summary="",
        status=SnapshotTargetStatus.PROPOSED,
    )


class SnapshotTargetRule(Protocol):
    """A rule a snapshot target must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotTarget) -> list[str]: ...


@dataclass
class SnapshotTargetCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotTargetRequiredCodeRule:
    message: str

    def check(self, item: SnapshotTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotTargetRequiredLabelRule:
    message: str

    def check(self, item: SnapshotTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotTargetRequiredModelIdRule:
    message: str

    def check(self, item: SnapshotTarget) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotTargetValidator:
    """Runs every rule of a snapshot target."""

    rules: list[SnapshotTargetRule]

    def validate(self, item: SnapshotTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_target_validator() -> SnapshotTargetValidator:
    return SnapshotTargetValidator(
        rules=[SnapshotTargetCodePrefixRule(prefix="OPS"), SnapshotTargetRequiredCodeRule(message="snapshot target needs a value"), SnapshotTargetRequiredLabelRule(message="snapshot target needs an entry"), SnapshotTargetRequiredModelIdRule(message="snapshot target needs an entry")],
    )


class SnapshotTargetStore(Protocol):
    """Keeps snapshot targets by code."""

    def find(self, code: str) -> SnapshotTarget | None: ...

    def save(self, item: SnapshotTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotTarget]: ...


@dataclass
class MemorySnapshotTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotTarget]
    order: list[str]

    def find(self, code: str) -> SnapshotTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotTarget) -> None:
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

    def list(self) -> list[SnapshotTarget]:
        out: list[SnapshotTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_target_store() -> SnapshotTargetStore:
    return MemorySnapshotTargetStore(items={}, order=[])


@dataclass
class CachedSnapshotTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotTargetStore
    entries: dict[str, SnapshotTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotTarget]:
        return self.inner.list()


def new_cached_snapshot_target_store(
    inner: MemorySnapshotTargetStore,
    ttl: int,
    clock: Clock,
) -> SnapshotTargetStore:
    return CachedSnapshotTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotTargetQuery:
    """Selects snapshot targets. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotTarget]) -> list[SnapshotTarget]:
        matched: list[SnapshotTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_targets(store: SnapshotTargetStore, query: SnapshotTargetQuery) -> list[SnapshotTarget]:
    return query.apply(store.list())


class SnapshotTargetFactor(Protocol):
    """One step of the snapshot target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotTarget, value: float) -> float: ...


@dataclass
class TieredSnapshotTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SnapshotTargetBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: SnapshotTarget, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class FlaggedSnapshotTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelSnapshotTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SnapshotTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SnapshotTargetEngine:
    """Runs the snapshot target steps in order and keeps a trace of each."""

    steps: list[SnapshotTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SnapshotTarget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_snapshot_target_engine(flags: Registry) -> SnapshotTargetEngine:
    return SnapshotTargetEngine(
        steps=[TieredSnapshotTargetAdjuster(bounds=[1677.0, 6050.0, 9068.0], rates=[0.97, 1.04, 0.8]), SnapshotTargetBatchSizeOffsetAdjuster(weight=0.35), FlaggedSnapshotTargetAdjuster(flags=flags, flag="snapshot-target-lenient", percent=-3.8), LabelSnapshotTargetAdjuster(factors={"east": 0.96, "retail": 1.16, "north": 0.72})],
        trace=[],
        floor=2.6,
        ceiling=42438.6,
    )


@dataclass
class SnapshotTargetView:
    """How screens and exports show a snapshot target."""

    code_text: str
    label: str
    model_id: str
    batch_size_text: str
    summary: str
    status_label: str


def to_snapshot_target_view(item: SnapshotTarget) -> SnapshotTargetView:
    return SnapshotTargetView(
        code_text=truncate(item.code, 120),
        label=item.label,
        model_id=item.model_id,
        batch_size_text=str(item.batch_size),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_target_views(items: list[SnapshotTarget]) -> list[SnapshotTargetView]:
    views: list[SnapshotTargetView] = []
    for item in items:
        views.append(to_snapshot_target_view(item))
    return views


def sum_snapshot_target_view(view: SnapshotTargetView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_batch_size)


@dataclass
class SnapshotTargetService:
    """Moves snapshot targets through their life cycle and keeps a journal of what it did."""

    store: SnapshotTargetStore
    validator: SnapshotTargetValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot target {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot target {code} not found")
        result = self.engine.compute(item)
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


def new_snapshot_target_service(store: SnapshotTargetStore, clock: Clock, flags: Registry) -> SnapshotTargetService:
    return SnapshotTargetService(
        store=store,
        validator=default_snapshot_target_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_target_engine(flags),
    )


def probe_snapshot_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_snapshot_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def snapshot_target_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def snapshot_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
