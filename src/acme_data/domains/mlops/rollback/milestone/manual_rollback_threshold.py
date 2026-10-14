"""Manual rollback thresholds: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class ManualRollbackThresholdStatus(StrEnum):
    """Where a manual rollback threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualRollbackThreshold:
    """A manual rollback threshold as the rollback team keeps it."""

    code: str
    name: str
    active: bool
    rate: float
    reviewer: str
    status: ManualRollbackThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRollbackThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualRollbackThresholdStatus) -> bool:
        match self.status:
            case ManualRollbackThresholdStatus.NEW:
                match next_:
                    case ManualRollbackThresholdStatus.QUEUED:
                        return True
                return False
            case ManualRollbackThresholdStatus.QUEUED:
                return next_ == ManualRollbackThresholdStatus.FAILED
            case ManualRollbackThresholdStatus.RUNNING:
                return next_ == ManualRollbackThresholdStatus.DONE or next_ == ManualRollbackThresholdStatus.FAILED
            case ManualRollbackThresholdStatus.DONE:
                return next_ == ManualRollbackThresholdStatus.FAILED
        return False

    def move_to(self, next_: ManualRollbackThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual rollback threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> ManualRollbackThreshold:
        return ManualRollbackThreshold(
            code=self.code,
            name=self.name,
            active=self.active,
            rate=self.rate,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_rollback_threshold(code: str, name: str) -> ManualRollbackThreshold:
    """Starts a manual rollback threshold in status new."""
    return ManualRollbackThreshold(
        code=code,
        name=name,
        active=False,
        rate=0.0,
        reviewer="",
        status=ManualRollbackThresholdStatus.NEW,
    )


class ManualRollbackThresholdRule(Protocol):
    """A rule a manual rollback threshold must pass. Check returns its problems, or none."""

    def check(self, item: ManualRollbackThreshold) -> list[str]: ...


@dataclass
class ManualRollbackThresholdActiveGuardRule:
    limit: float

    def check(self, item: ManualRollbackThreshold) -> list[str]:
        if item.active and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while active"]
        return []


@dataclass
class ManualRollbackThresholdCodePrefixRule:
    prefix: str

    def check(self, item: ManualRollbackThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualRollbackThresholdNameLengthRule:
    max_length: int

    def check(self, item: ManualRollbackThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRollbackThresholdRequiredNameRule:
    message: str

    def check(self, item: ManualRollbackThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRollbackThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualRollbackThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class ManualRollbackThresholdValidator:
    """Runs every rule of a manual rollback threshold."""

    rules: list[ManualRollbackThresholdRule]

    def validate(self, item: ManualRollbackThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualRollbackThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRollbackThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_rollback_threshold_validator() -> ManualRollbackThresholdValidator:
    return ManualRollbackThresholdValidator(
        rules=[ManualRollbackThresholdActiveGuardRule(limit=9.6), ManualRollbackThresholdCodePrefixRule(prefix="Q"), ManualRollbackThresholdNameLengthRule(max_length=120), ManualRollbackThresholdRequiredNameRule(message="manual rollback threshold needs an entry"), ManualRollbackThresholdAllowedCodeRule(allowed=["default", "seasonal"])],
    )


class ManualRollbackThresholdStore(Protocol):
    """Keeps manual rollback thresholds by code."""

    def find(self, code: str) -> ManualRollbackThreshold | None: ...

    def save(self, item: ManualRollbackThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRollbackThreshold]: ...


@dataclass
class MemoryManualRollbackThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRollbackThreshold]
    order: list[str]

    def find(self, code: str) -> ManualRollbackThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRollbackThreshold) -> None:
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

    def list(self) -> list[ManualRollbackThreshold]:
        out: list[ManualRollbackThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_rollback_threshold_store() -> ManualRollbackThresholdStore:
    return MemoryManualRollbackThresholdStore(items={}, order=[])


@dataclass
class CachedManualRollbackThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRollbackThresholdStore
    entries: dict[str, ManualRollbackThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRollbackThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRollbackThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRollbackThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRollbackThreshold]:
        return self.inner.list()


def new_cached_manual_rollback_threshold_store(
    inner: MemoryManualRollbackThresholdStore,
    ttl: int,
    clock: Clock,
) -> ManualRollbackThresholdStore:
    return CachedManualRollbackThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRollbackThresholdQuery:
    """Selects manual rollback thresholds. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRollbackThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRollbackThreshold]) -> list[ManualRollbackThreshold]:
        matched: list[ManualRollbackThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_rollback_thresholds(
    store: ManualRollbackThresholdStore,
    query: ManualRollbackThresholdQuery,
) -> list[ManualRollbackThreshold]:
    return query.apply(store.list())


class ManualRollbackThresholdModifier(Protocol):
    """One step of the manual rollback threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRollbackThreshold, value: float) -> float: ...


@dataclass
class MinimumManualRollbackThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualRollbackThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualRollbackThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualRollbackThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameManualRollbackThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualRollbackThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualRollbackThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRollbackThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualRollbackThresholdRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ManualRollbackThreshold, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class ManualRollbackThresholdEngine:
    """Runs the manual rollback threshold steps in order and keeps a trace of each."""

    steps: list[ManualRollbackThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualRollbackThreshold) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRollbackThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_rollback_threshold_engine(flags: Registry) -> ManualRollbackThresholdEngine:
    return ManualRollbackThresholdEngine(
        steps=[MinimumManualRollbackThresholdAdjuster(minimum=46.9), TieredManualRollbackThresholdAdjuster(bounds=[3098.0, 7776.0], rates=[0.94, 1.0]), NameManualRollbackThresholdAdjuster(factors={"online": 0.98, "retail": 1.18, "south": 0.77}), FlaggedManualRollbackThresholdAdjuster(flags=flags, flag="manual-rollback-threshold-batched", percent=-8.1), ManualRollbackThresholdRateOffsetAdjuster(weight=1.38)],
        trace=[],
        floor=3.2,
        ceiling=36530.3,
    )


@dataclass
class ManualRollbackThresholdView:
    """How screens and exports show a manual rollback threshold."""

    code_text: str
    name_text: str
    active: str
    rate: str
    reviewer_text: str
    status_label: str


def to_manual_rollback_threshold_view(item: ManualRollbackThreshold) -> ManualRollbackThresholdView:
    return ManualRollbackThresholdView(
        code_text=item.code,
        name_text=item.name,
        active=f"{item.active}",
        rate=format(item.rate, ".2f"),
        reviewer_text=truncate(item.reviewer, 40),
        status_label=f"{item.status}".upper(),
    )


def to_manual_rollback_threshold_views(items: list[ManualRollbackThreshold]) -> list[ManualRollbackThresholdView]:
    views: list[ManualRollbackThresholdView] = []
    for item in items:
        views.append(to_manual_rollback_threshold_view(item))
    return views


def sum_manual_rollback_threshold_view(view: ManualRollbackThresholdView) -> float:
    parsed_rate = float(view.rate)
    return parsed_rate


@dataclass
class ManualRollbackThresholdDesk:
    """Moves manual rollback thresholds through their life cycle and keeps a journal of what it did."""

    store: ManualRollbackThresholdStore
    validator: ManualRollbackThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ManualRollbackThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rollback threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualRollbackThresholdStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rollback threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualRollbackThresholdStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rollback threshold {code} not found")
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


def new_manual_rollback_threshold_desk(
    store: ManualRollbackThresholdStore,
    clock: Clock,
    flags: Registry,
) -> ManualRollbackThresholdDesk:
    return ManualRollbackThresholdDesk(
        store=store,
        validator=default_manual_rollback_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_rollback_threshold_engine(flags),
    )


def manual_rollback_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def manual_rollback_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_rollback_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_rollback_threshold(score: float) -> str:
    """Names the band a manual rollback threshold score falls in."""
    if score < 24.8:
        return "watch"
    if score < 33.8:
        return "elevated"
    if score < 38.4:
        return "ok"
    if score < 41.3:
        return "critical"
    return "minimal"
