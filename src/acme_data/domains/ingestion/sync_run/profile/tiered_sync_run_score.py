"""Tiered sync run scores: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TieredSyncRunScoreStatus(StrEnum):
    """Where a tiered sync run score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredSyncRunScore:
    """The record of a tiered sync run score and its current status."""

    code: str
    name: str
    capacity: int
    bytes_scanned: int
    ratio: float
    status: TieredSyncRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSyncRunScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredSyncRunScoreStatus) -> bool:
        match self.status:
            case TieredSyncRunScoreStatus.NEW:
                return next_ == TieredSyncRunScoreStatus.QUEUED
            case TieredSyncRunScoreStatus.QUEUED:
                return next_ == TieredSyncRunScoreStatus.FAILED
            case TieredSyncRunScoreStatus.RUNNING:
                match next_:
                    case TieredSyncRunScoreStatus.DONE | TieredSyncRunScoreStatus.FAILED:
                        return True
                return False
            case TieredSyncRunScoreStatus.DONE:
                return next_ == TieredSyncRunScoreStatus.FAILED
        return False

    def move_to(self, next_: TieredSyncRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered sync run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_load(self) -> float:
        return round(float(self.bytes_scanned) + float(self.capacity), 2)

    def copy(self) -> TieredSyncRunScore:
        return TieredSyncRunScore(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            bytes_scanned=self.bytes_scanned,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_sync_run_score(code: str, name: str) -> TieredSyncRunScore:
    """Starts a tiered sync run score in status new."""
    return TieredSyncRunScore(
        code=code,
        name=name,
        capacity=0,
        bytes_scanned=0,
        ratio=0.0,
        status=TieredSyncRunScoreStatus.NEW,
    )


class TieredSyncRunScoreRule(Protocol):
    """A rule a tiered sync run score must pass. Check returns its problems, or none."""

    def check(self, item: TieredSyncRunScore) -> list[str]: ...


@dataclass
class TieredSyncRunScoreCodePrefixRule:
    prefix: str

    def check(self, item: TieredSyncRunScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredSyncRunScoreRequiredCodeRule:
    message: str

    def check(self, item: TieredSyncRunScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSyncRunScoreRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredSyncRunScore) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class TieredSyncRunScoreBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: TieredSyncRunScore) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSyncRunScoreCapacityRangeRule:
    min: int
    max: int

    def check(self, item: TieredSyncRunScore) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSyncRunScoreValidator:
    """Runs every rule of a tiered sync run score."""

    rules: list[TieredSyncRunScoreRule]

    def validate(self, item: TieredSyncRunScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredSyncRunScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSyncRunScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_sync_run_score_validator() -> TieredSyncRunScoreValidator:
    return TieredSyncRunScoreValidator(
        rules=[TieredSyncRunScoreCodePrefixRule(prefix="ACM"), TieredSyncRunScoreRequiredCodeRule(message="tiered sync run score needs an entry"), TieredSyncRunScoreRatioRangeRule(min=2.6, max=4127.7), TieredSyncRunScoreBytesScannedRangeRule(min=64, max=1000), TieredSyncRunScoreCapacityRangeRule(min=80, max=255)],
    )


class TieredSyncRunScoreStore(Protocol):
    """Keeps tiered sync run scores by code."""

    def find(self, code: str) -> TieredSyncRunScore | None: ...

    def save(self, item: TieredSyncRunScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSyncRunScore]: ...


@dataclass
class MemoryTieredSyncRunScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSyncRunScore]
    order: list[str]

    def find(self, code: str) -> TieredSyncRunScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSyncRunScore) -> None:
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

    def list(self) -> list[TieredSyncRunScore]:
        out: list[TieredSyncRunScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_sync_run_score_store() -> TieredSyncRunScoreStore:
    return MemoryTieredSyncRunScoreStore(items={}, order=[])


@dataclass
class CachedTieredSyncRunScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSyncRunScoreStore
    entries: dict[str, TieredSyncRunScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSyncRunScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSyncRunScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSyncRunScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSyncRunScore]:
        return self.inner.list()


def new_cached_tiered_sync_run_score_store(
    inner: MemoryTieredSyncRunScoreStore,
    ttl: int,
    clock: Clock,
) -> TieredSyncRunScoreStore:
    return CachedTieredSyncRunScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredSyncRunScoreQuery:
    """Selects tiered sync run scores. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSyncRunScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSyncRunScore]) -> list[TieredSyncRunScore]:
        matched: list[TieredSyncRunScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_sync_run_scores(
    store: TieredSyncRunScoreStore,
    query: TieredSyncRunScoreQuery,
) -> list[TieredSyncRunScore]:
    return query.apply(store.list())


class TieredSyncRunScoreStep(Protocol):
    """One step of the tiered sync run score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredSyncRunScore, value: float) -> float: ...


@dataclass
class FlaggedTieredSyncRunScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredSyncRunScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSyncRunScoreBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: TieredSyncRunScore, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CapTieredSyncRunScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredSyncRunScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredSyncRunScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredSyncRunScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredSyncRunScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredSyncRunScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTieredSyncRunScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredSyncRunScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredSyncRunScoreEngine:
    """Runs the tiered sync run score steps in order and keeps a trace of each."""

    steps: list[TieredSyncRunScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredSyncRunScore) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredSyncRunScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_sync_run_score_engine(flags: Registry) -> TieredSyncRunScoreEngine:
    return TieredSyncRunScoreEngine(
        steps=[FlaggedTieredSyncRunScoreAdjuster(flags=flags, flag="tiered-sync-run-score-scheduled", percent=5.8), TieredSyncRunScoreBytesScannedOffsetAdjuster(weight=0.55), CapTieredSyncRunScoreAdjuster(cap=14183.0), PercentTieredSyncRunScoreAdjuster(percent=-19.8), RoundingTieredSyncRunScoreAdjuster(step=0.1), TieredTieredSyncRunScoreAdjuster(bounds=[1732.0, 6451.0, 8933.0], rates=[1.07, 1.04, 1.14])],
        trace=[],
        floor=2.6,
        ceiling=42137.0,
    )


@dataclass
class TieredSyncRunScoreView:
    """How screens and exports show a tiered sync run score."""

    code: str
    name_text: str
    capacity: str
    bytes_scanned: str
    ratio_text: str
    status_label: str


def to_tiered_sync_run_score_view(item: TieredSyncRunScore) -> TieredSyncRunScoreView:
    return TieredSyncRunScoreView(
        code=item.code,
        name_text=item.name,
        capacity=str(item.capacity),
        bytes_scanned=str(item.bytes_scanned),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_sync_run_score_views(items: list[TieredSyncRunScore]) -> list[TieredSyncRunScoreView]:
    views: list[TieredSyncRunScoreView] = []
    for item in items:
        views.append(to_tiered_sync_run_score_view(item))
    return views


def sum_tiered_sync_run_score_view(view: TieredSyncRunScoreView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_capacity) + float(parsed_bytes_scanned) + parsed_ratio


def classify_tiered_sync_run_score(score: float) -> str:
    """Names the band a tiered sync run score score falls in."""
    if score < 4.7:
        return "low"
    if score < 15.7:
        return "high"
    if score < 30.8:
        return "critical"
    return "minimal"


def merge_tiered_sync_run_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
