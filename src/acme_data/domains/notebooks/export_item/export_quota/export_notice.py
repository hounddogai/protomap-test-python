"""Export notices: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ExportNoticeStatus(StrEnum):
    """Where a export notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExportNotice:
    """A export notice. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    cost: float
    attempts: int
    freshness_hours: int
    limit: int
    score: float
    ends_at: int
    retries: int
    unit: str
    status: ExportNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExportNoticeStatus) -> bool:
        match self.status:
            case ExportNoticeStatus.IDLE:
                return next_ == ExportNoticeStatus.READY or next_ == ExportNoticeStatus.DRAINING
            case ExportNoticeStatus.WARMING:
                return next_ == ExportNoticeStatus.READY or next_ == ExportNoticeStatus.STOPPED
            case ExportNoticeStatus.READY:
                match next_:
                    case ExportNoticeStatus.DRAINING:
                        return True
                return False
            case ExportNoticeStatus.DRAINING:
                match next_:
                    case ExportNoticeStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_volume(self) -> float:
        return round(float(self.retries) - float(self.attempts), 2)

    def copy(self) -> ExportNotice:
        return ExportNotice(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            cost=self.cost,
            attempts=self.attempts,
            freshness_hours=self.freshness_hours,
            limit=self.limit,
            score=self.score,
            ends_at=self.ends_at,
            retries=self.retries,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_export_notice(code: str, name: str) -> ExportNotice:
    """Starts a export notice in status idle."""
    return ExportNotice(
        code=code,
        name=name,
        quantity=0,
        cost=0.0,
        attempts=0,
        freshness_hours=0,
        limit=0,
        score=0.0,
        ends_at=0,
        retries=0,
        unit="",
        status=ExportNoticeStatus.IDLE,
    )


class ExportNoticeRule(Protocol):
    """A rule a export notice must pass. Check returns its problems, or none."""

    def check(self, item: ExportNotice) -> list[str]: ...


@dataclass
class ExportNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ExportNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class ExportNoticeAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ExportNotice) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportNoticeRequiredCodeRule:
    message: str

    def check(self, item: ExportNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportNoticeUnitLengthRule:
    max_length: int

    def check(self, item: ExportNotice) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportNoticeValidator:
    """Runs every rule of a export notice."""

    rules: list[ExportNoticeRule]

    def validate(self, item: ExportNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_notice_validator() -> ExportNoticeValidator:
    return ExportNoticeValidator(
        rules=[ExportNoticeAllowedCodeRule(allowed=["global", "legacy"]), ExportNoticeAttemptsRangeRule(min=32, max=64), ExportNoticeRequiredCodeRule(message="export notice needs this field"), ExportNoticeUnitLengthRule(max_length=64)],
    )


class ExportNoticeStore(Protocol):
    """Keeps export notices by code."""

    def find(self, code: str) -> ExportNotice | None: ...

    def save(self, item: ExportNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportNotice]: ...


@dataclass
class MemoryExportNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportNotice]
    order: list[str]

    def find(self, code: str) -> ExportNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportNotice) -> None:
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

    def list(self) -> list[ExportNotice]:
        out: list[ExportNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_notice_store() -> ExportNoticeStore:
    return MemoryExportNoticeStore(items={}, order=[])


@dataclass
class CachedExportNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportNoticeStore
    entries: dict[str, ExportNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportNotice]:
        return self.inner.list()


def new_cached_export_notice_store(inner: MemoryExportNoticeStore, ttl: int, clock: Clock) -> ExportNoticeStore:
    return CachedExportNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportNoticeQuery:
    """Selects export notices. Empty fields match all."""

    unit: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportNotice]) -> list[ExportNotice]:
        matched: list[ExportNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_notices(store: ExportNoticeStore, query: ExportNoticeQuery) -> list[ExportNotice]:
    return query.apply(store.list())


class ExportNoticeAdjuster(Protocol):
    """One step of the export notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportNotice, value: float) -> float: ...


@dataclass
class PercentExportNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitExportNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ExportNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingExportNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExportNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExportNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExportNoticeAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ExportNotice, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class ExportNoticeEngine:
    """Runs the export notice steps in order and keeps a trace of each."""

    steps: list[ExportNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportNotice) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_notice_engine() -> ExportNoticeEngine:
    return ExportNoticeEngine(
        steps=[PercentExportNoticeAdjuster(percent=7.2), UnitExportNoticeAdjuster(factors={"south": 1.25, "west": 0.82, "retail": 1.15}), RoundingExportNoticeAdjuster(step=5.0), TieredExportNoticeAdjuster(bounds=[2632.0, 3882.0], rates=[1.18, 1.17]), CapExportNoticeAdjuster(cap=37593.0), ExportNoticeAttemptsOffsetAdjuster(weight=1.57)],
        trace=[],
        floor=0.3,
        ceiling=67821.7,
    )


def merge_export_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def export_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
