"""Manual glossary term snapshots: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class ManualGlossaryTermSnapshotStatus(StrEnum):
    """Where a manual glossary term snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualGlossaryTermSnapshot:
    """The record of a manual glossary term snapshot and its current status."""

    code: str
    title: str
    currency: str
    feature_name: str
    batch_size: int
    tags: list[str]
    status: ManualGlossaryTermSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualGlossaryTermSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualGlossaryTermSnapshotStatus) -> bool:
        match self.status:
            case ManualGlossaryTermSnapshotStatus.IDLE:
                return next_ == ManualGlossaryTermSnapshotStatus.DRAINING or next_ == ManualGlossaryTermSnapshotStatus.STOPPED
            case ManualGlossaryTermSnapshotStatus.WARMING:
                match next_:
                    case ManualGlossaryTermSnapshotStatus.READY | ManualGlossaryTermSnapshotStatus.DRAINING:
                        return True
                return False
            case ManualGlossaryTermSnapshotStatus.READY:
                return next_ == ManualGlossaryTermSnapshotStatus.STOPPED
            case ManualGlossaryTermSnapshotStatus.DRAINING:
                return next_ == ManualGlossaryTermSnapshotStatus.STOPPED
        return False

    def move_to(self, next_: ManualGlossaryTermSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual glossary term snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> ManualGlossaryTermSnapshot:
        return ManualGlossaryTermSnapshot(
            code=self.code,
            title=self.title,
            currency=self.currency,
            feature_name=self.feature_name,
            batch_size=self.batch_size,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_glossary_term_snapshot(code: str, title: str) -> ManualGlossaryTermSnapshot:
    """Starts a manual glossary term snapshot in status idle."""
    return ManualGlossaryTermSnapshot(
        code=code,
        title=title,
        currency="",
        feature_name="",
        batch_size=0,
        tags=[],
        status=ManualGlossaryTermSnapshotStatus.IDLE,
    )


class ManualGlossaryTermSnapshotRule(Protocol):
    """A rule a manual glossary term snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ManualGlossaryTermSnapshot) -> list[str]: ...


@dataclass
class ManualGlossaryTermSnapshotRequiredCodeRule:
    message: str

    def check(self, item: ManualGlossaryTermSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualGlossaryTermSnapshotCurrencyLengthRule:
    max_length: int

    def check(self, item: ManualGlossaryTermSnapshot) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualGlossaryTermSnapshotAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: ManualGlossaryTermSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is above maximum"]
        return []


@dataclass
class ManualGlossaryTermSnapshotBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ManualGlossaryTermSnapshot) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualGlossaryTermSnapshotValidator:
    """Runs every rule of a manual glossary term snapshot."""

    rules: list[ManualGlossaryTermSnapshotRule]

    def validate(self, item: ManualGlossaryTermSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualGlossaryTermSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualGlossaryTermSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_glossary_term_snapshot_validator() -> ManualGlossaryTermSnapshotValidator:
    return ManualGlossaryTermSnapshotValidator(
        rules=[ManualGlossaryTermSnapshotRequiredCodeRule(message="manual glossary term snapshot needs an entry"), ManualGlossaryTermSnapshotCurrencyLengthRule(max_length=64), ManualGlossaryTermSnapshotAllowedCurrencyRule(allowed=[]), ManualGlossaryTermSnapshotBatchSizeRangeRule(min=64, max=64)],
    )


class ManualGlossaryTermSnapshotStore(Protocol):
    """Keeps manual glossary term snapshots by code."""

    def find(self, code: str) -> ManualGlossaryTermSnapshot | None: ...

    def save(self, item: ManualGlossaryTermSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualGlossaryTermSnapshot]: ...


@dataclass
class MemoryManualGlossaryTermSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualGlossaryTermSnapshot]
    order: list[str]

    def find(self, code: str) -> ManualGlossaryTermSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualGlossaryTermSnapshot) -> None:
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

    def list(self) -> list[ManualGlossaryTermSnapshot]:
        out: list[ManualGlossaryTermSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_glossary_term_snapshot_store() -> ManualGlossaryTermSnapshotStore:
    return MemoryManualGlossaryTermSnapshotStore(items={}, order=[])


@dataclass
class CachedManualGlossaryTermSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualGlossaryTermSnapshotStore
    entries: dict[str, ManualGlossaryTermSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualGlossaryTermSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualGlossaryTermSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualGlossaryTermSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualGlossaryTermSnapshot]:
        return self.inner.list()


def new_cached_manual_glossary_term_snapshot_store(
    inner: MemoryManualGlossaryTermSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ManualGlossaryTermSnapshotStore:
    return CachedManualGlossaryTermSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualGlossaryTermSnapshotQuery:
    """Selects manual glossary term snapshots. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualGlossaryTermSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualGlossaryTermSnapshot]) -> list[ManualGlossaryTermSnapshot]:
        matched: list[ManualGlossaryTermSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_glossary_term_snapshots(
    store: ManualGlossaryTermSnapshotStore,
    query: ManualGlossaryTermSnapshotQuery,
) -> list[ManualGlossaryTermSnapshot]:
    return query.apply(store.list())


class ManualGlossaryTermSnapshotFactor(Protocol):
    """One step of the manual glossary term snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualGlossaryTermSnapshot, value: float) -> float: ...


@dataclass
class FlaggedManualGlossaryTermSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualGlossaryTermSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualGlossaryTermSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualGlossaryTermSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleManualGlossaryTermSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualGlossaryTermSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualGlossaryTermSnapshotBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ManualGlossaryTermSnapshot, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class ManualGlossaryTermSnapshotEngine:
    """Runs the manual glossary term snapshot steps in order and keeps a trace of each."""

    steps: list[ManualGlossaryTermSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualGlossaryTermSnapshot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualGlossaryTermSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_glossary_term_snapshot_engine(flags: Registry) -> ManualGlossaryTermSnapshotEngine:
    return ManualGlossaryTermSnapshotEngine(
        steps=[FlaggedManualGlossaryTermSnapshotAdjuster(flags=flags, flag="manual-glossary-term-snapshot-legacy", percent=-0.5), TieredManualGlossaryTermSnapshotAdjuster(bounds=[748.0, 2982.0, 3891.0, 7467.0], rates=[1.02, 0.94, 0.86, 0.84]), TitleManualGlossaryTermSnapshotAdjuster(factors={"online": 0.9, "east": 1.33}), ManualGlossaryTermSnapshotBatchSizeOffsetAdjuster(weight=1.95)],
        trace=[],
        floor=3.5,
        ceiling=92479.9,
    )


def normalize_manual_glossary_term_snapshot_code(code: str) -> str:
    """Puts a manual glossary term snapshot code in its canonical MGTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MGTS-"):
        return clean
    return f"MGTS-{clean.replace(' ', '-')}"


def merge_manual_glossary_term_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
