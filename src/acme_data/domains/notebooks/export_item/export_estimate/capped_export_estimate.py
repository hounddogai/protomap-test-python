"""Capped export estimates: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class CappedExportEstimateStatus(StrEnum):
    """Where a capped export estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedExportEstimate:
    """A capped export estimate. Its code is unique within a tenant."""

    code: str
    title: str
    visible: bool
    channel: str
    rate: float
    starts_at: int
    bytes_scanned: int
    status: CappedExportEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExportEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedExportEstimateStatus) -> bool:
        match self.status:
            case CappedExportEstimateStatus.CREATED:
                return next_ == CappedExportEstimateStatus.VALIDATED or next_ == CappedExportEstimateStatus.RETIRED
            case CappedExportEstimateStatus.VALIDATED:
                return next_ == CappedExportEstimateStatus.RETIRED
            case CappedExportEstimateStatus.PUBLISHED:
                return next_ == CappedExportEstimateStatus.RETIRED
        return False

    def move_to(self, next_: CappedExportEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped export estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.bytes_scanned) - float(self.starts_at), 2)

    def copy(self) -> CappedExportEstimate:
        return CappedExportEstimate(
            code=self.code,
            title=self.title,
            visible=self.visible,
            channel=self.channel,
            rate=self.rate,
            starts_at=self.starts_at,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_export_estimate(code: str, title: str) -> CappedExportEstimate:
    """Starts a capped export estimate in status created."""
    return CappedExportEstimate(
        code=code,
        title=title,
        visible=False,
        channel="",
        rate=0.0,
        starts_at=0,
        bytes_scanned=0,
        status=CappedExportEstimateStatus.CREATED,
    )


class CappedExportEstimateRule(Protocol):
    """A rule a capped export estimate must pass. Check returns its problems, or none."""

    def check(self, item: CappedExportEstimate) -> list[str]: ...


@dataclass
class CappedExportEstimateTitleLengthRule:
    max_length: int

    def check(self, item: CappedExportEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExportEstimateRequiredCodeRule:
    message: str

    def check(self, item: CappedExportEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExportEstimateVisibleGuardRule:
    limit: float

    def check(self, item: CappedExportEstimate) -> list[str]:
        if item.visible and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while visible"]
        return []


@dataclass
class CappedExportEstimateValidator:
    """Runs every rule of a capped export estimate."""

    rules: list[CappedExportEstimateRule]

    def validate(self, item: CappedExportEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedExportEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExportEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_export_estimate_validator() -> CappedExportEstimateValidator:
    return CappedExportEstimateValidator(
        rules=[CappedExportEstimateTitleLengthRule(max_length=16), CappedExportEstimateRequiredCodeRule(message="capped export estimate needs a value"), CappedExportEstimateVisibleGuardRule(limit=0.5)],
    )


class CappedExportEstimateStore(Protocol):
    """Keeps capped export estimates by code."""

    def find(self, code: str) -> CappedExportEstimate | None: ...

    def save(self, item: CappedExportEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExportEstimate]: ...


@dataclass
class MemoryCappedExportEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExportEstimate]
    order: list[str]

    def find(self, code: str) -> CappedExportEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExportEstimate) -> None:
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

    def list(self) -> list[CappedExportEstimate]:
        out: list[CappedExportEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_export_estimate_store() -> CappedExportEstimateStore:
    return MemoryCappedExportEstimateStore(items={}, order=[])


@dataclass
class CachedCappedExportEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExportEstimateStore
    entries: dict[str, CappedExportEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExportEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExportEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExportEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExportEstimate]:
        return self.inner.list()


def new_cached_capped_export_estimate_store(
    inner: MemoryCappedExportEstimateStore,
    ttl: int,
    clock: Clock,
) -> CappedExportEstimateStore:
    return CachedCappedExportEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExportEstimateQuery:
    """Selects capped export estimates. Empty fields match all."""

    channel: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExportEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExportEstimate]) -> list[CappedExportEstimate]:
        matched: list[CappedExportEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_export_estimates(
    store: CappedExportEstimateStore,
    query: CappedExportEstimateQuery,
) -> list[CappedExportEstimate]:
    return query.apply(store.list())


class CappedExportEstimateFactor(Protocol):
    """One step of the capped export estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedExportEstimate, value: float) -> float: ...


@dataclass
class CapCappedExportEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedExportEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCappedExportEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedExportEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCappedExportEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedExportEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedExportEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedExportEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedExportEstimateEngine:
    """Runs the capped export estimate steps in order and keeps a trace of each."""

    steps: list[CappedExportEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedExportEstimate) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedExportEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_export_estimate_engine() -> CappedExportEstimateEngine:
    return CappedExportEstimateEngine(
        steps=[CapCappedExportEstimateAdjuster(cap=14787.0), TieredCappedExportEstimateAdjuster(bounds=[766.0, 7340.0], rates=[1.12, 0.84]), PercentCappedExportEstimateAdjuster(percent=2.7), MinimumCappedExportEstimateAdjuster(minimum=49.6)],
        trace=[],
        floor=2.1,
        ceiling=37251.4,
    )


@dataclass
class CappedExportEstimateView:
    """How screens and exports show a capped export estimate."""

    code: str
    title: str
    visible: str
    channel: str
    rate: str
    starts_at_text: str
    bytes_scanned: str
    status_label: str


def to_capped_export_estimate_view(item: CappedExportEstimate) -> CappedExportEstimateView:
    return CappedExportEstimateView(
        code=truncate(item.code, 64),
        title=item.title,
        visible=f"{item.visible}",
        channel=item.channel,
        rate=format(item.rate, ".2f"),
        starts_at_text=str(item.starts_at),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_capped_export_estimate_views(items: list[CappedExportEstimate]) -> list[CappedExportEstimateView]:
    views: list[CappedExportEstimateView] = []
    for item in items:
        views.append(to_capped_export_estimate_view(item))
    return views


def sum_capped_export_estimate_view(view: CappedExportEstimateView) -> float:
    parsed_rate = float(view.rate)
    parsed_starts_at = int(view.starts_at_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_rate + float(parsed_starts_at) + float(parsed_bytes_scanned)


@dataclass
class CappedExportEstimateWorkflow:
    """Moves capped export estimates through their life cycle and keeps a journal of what it did."""

    store: CappedExportEstimateStore
    validator: CappedExportEstimateValidator
    clock: Clock
    journal: list[str]
    engine: CappedExportEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped export estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedExportEstimateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped export estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedExportEstimateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped export estimate {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_export_estimate_workflow(
    store: CappedExportEstimateStore,
    clock: Clock,
) -> CappedExportEstimateWorkflow:
    return CappedExportEstimateWorkflow(
        store=store,
        validator=default_capped_export_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_export_estimate_engine(),
    )


def merge_capped_export_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_export_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
