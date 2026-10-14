"""Sync run thresholds: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class SyncRunThresholdStatus(StrEnum):
    """Where a sync run threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SyncRunThreshold:
    """One sync run threshold, with what the planners need to act on it."""

    code: str
    label: str
    dataset_id: str
    contact_email: str
    partition: str
    currency: str
    ceiling: float
    summary: str
    segment: str
    active: bool
    status: SyncRunThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SyncRunThresholdStatus) -> bool:
        match self.status:
            case SyncRunThresholdStatus.IDLE:
                match next_:
                    case SyncRunThresholdStatus.DRAINING:
                        return True
                return False
            case SyncRunThresholdStatus.WARMING:
                return next_ == SyncRunThresholdStatus.READY or next_ == SyncRunThresholdStatus.DRAINING
            case SyncRunThresholdStatus.READY:
                match next_:
                    case SyncRunThresholdStatus.DRAINING | SyncRunThresholdStatus.STOPPED:
                        return True
                return False
            case SyncRunThresholdStatus.DRAINING:
                return next_ == SyncRunThresholdStatus.STOPPED
        return False

    def move_to(self, next_: SyncRunThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'sync run threshold'} {self.code}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> SyncRunThreshold:
        return SyncRunThreshold(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            contact_email=self.contact_email,
            partition=self.partition,
            currency=self.currency,
            ceiling=self.ceiling,
            summary=self.summary,
            segment=self.segment,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_sync_run_threshold(code: str, label: str) -> SyncRunThreshold:
    """Starts a sync run threshold in status idle."""
    return SyncRunThreshold(
        code=code,
        label=label,
        dataset_id="",
        contact_email="",
        partition="",
        currency="",
        ceiling=0.0,
        summary="",
        segment="",
        active=False,
        status=SyncRunThresholdStatus.IDLE,
    )


class SyncRunThresholdRule(Protocol):
    """A rule a sync run threshold must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunThreshold) -> list[str]: ...


@dataclass
class SyncRunThresholdRequiredContactEmailRule:
    message: str

    def check(self, item: SyncRunThreshold) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunThresholdDatasetIdLengthRule:
    max_length: int

    def check(self, item: SyncRunThreshold) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunThresholdRequiredCodeRule:
    message: str

    def check(self, item: SyncRunThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunThresholdLabelLengthRule:
    max_length: int

    def check(self, item: SyncRunThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SyncRunThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class SyncRunThresholdCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunThresholdValidator:
    """Runs every rule of a sync run threshold."""

    rules: list[SyncRunThresholdRule]

    def validate(self, item: SyncRunThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_threshold_validator() -> SyncRunThresholdValidator:
    return SyncRunThresholdValidator(
        rules=[SyncRunThresholdRequiredContactEmailRule(message="sync run threshold needs an entry"), SyncRunThresholdDatasetIdLengthRule(max_length=86400), SyncRunThresholdRequiredCodeRule(message="sync run threshold needs this field"), SyncRunThresholdLabelLengthRule(max_length=120), SyncRunThresholdAllowedCodeRule(allowed=["seasonal", "legacy", "weighted"]), SyncRunThresholdCodeLengthRule(max_length=3600)],
    )


class SyncRunThresholdStore(Protocol):
    """Keeps sync run thresholds by code."""

    def find(self, code: str) -> SyncRunThreshold | None: ...

    def save(self, item: SyncRunThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunThreshold]: ...


@dataclass
class MemorySyncRunThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunThreshold]
    order: list[str]

    def find(self, code: str) -> SyncRunThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunThreshold) -> None:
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

    def list(self) -> list[SyncRunThreshold]:
        out: list[SyncRunThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_threshold_store() -> SyncRunThresholdStore:
    return MemorySyncRunThresholdStore(items={}, order=[])


@dataclass
class CachedSyncRunThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunThresholdStore
    entries: dict[str, SyncRunThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunThreshold]:
        return self.inner.list()


def new_cached_sync_run_threshold_store(
    inner: MemorySyncRunThresholdStore,
    ttl: int,
    clock: Clock,
) -> SyncRunThresholdStore:
    return CachedSyncRunThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunThresholdQuery:
    """Selects sync run thresholds. Empty fields match all."""

    segment: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunThreshold]) -> list[SyncRunThreshold]:
        matched: list[SyncRunThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_thresholds(store: SyncRunThresholdStore, query: SyncRunThresholdQuery) -> list[SyncRunThreshold]:
    return query.apply(store.list())


class SyncRunThresholdModifier(Protocol):
    """One step of the sync run threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunThreshold, value: float) -> float: ...


@dataclass
class CapSyncRunThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SyncRunThresholdCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: SyncRunThreshold, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class SegmentSyncRunThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SyncRunThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSyncRunThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SyncRunThresholdEngine:
    """Runs the sync run threshold steps in order and keeps a trace of each."""

    steps: list[SyncRunThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SyncRunThreshold) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_sync_run_threshold_engine() -> SyncRunThresholdEngine:
    return SyncRunThresholdEngine(
        steps=[CapSyncRunThresholdAdjuster(cap=27147.0), SyncRunThresholdCeilingOffsetAdjuster(weight=0.52), SegmentSyncRunThresholdAdjuster(factors={"north": 0.94, "west": 0.92, "south": 1.3}), RoundingSyncRunThresholdAdjuster(step=0.05)],
        trace=[],
        floor=0.9,
        ceiling=80808.9,
    )


@dataclass
class SyncRunThresholdView:
    """How screens and exports show a sync run threshold."""

    code: str
    label: str
    dataset_id: str
    contact_email: str
    partition: str
    currency_text: str
    ceiling_text: str
    summary_text: str
    segment_text: str
    active: str
    status_label: str


def to_sync_run_threshold_view(item: SyncRunThreshold) -> SyncRunThresholdView:
    return SyncRunThresholdView(
        code=truncate(item.code, 80),
        label=item.label,
        dataset_id=truncate(item.dataset_id, 40),
        contact_email=item.contact_email,
        partition=item.partition,
        currency_text=item.currency,
        ceiling_text=format(item.ceiling, ".2f"),
        summary_text=item.summary,
        segment_text=truncate(item.segment, 40),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_threshold_views(items: list[SyncRunThreshold]) -> list[SyncRunThresholdView]:
    views: list[SyncRunThresholdView] = []
    for item in items:
        views.append(to_sync_run_threshold_view(item))
    return views


def sum_sync_run_threshold_view(view: SyncRunThresholdView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    return parsed_ceiling


@dataclass
class SyncRunThresholdDesk:
    """Moves sync run thresholds through their life cycle and keeps a journal of what it did."""

    store: SyncRunThresholdStore
    validator: SyncRunThresholdValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run threshold {code} not found")
        result = self.engine.evaluate(item)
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


def new_sync_run_threshold_desk(store: SyncRunThresholdStore, clock: Clock) -> SyncRunThresholdDesk:
    return SyncRunThresholdDesk(
        store=store,
        validator=default_sync_run_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_threshold_engine(),
    )


def sync_run_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_sync_run_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
