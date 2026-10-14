"""Adaptive schedule cycles: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.record_item.default_notebook_preference import (
    default_notebook_preference_bucket,
)
from acme_data.domains.notebooks.notebook.record_item.notebook_record import NotebookRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveScheduleCycleStatus(StrEnum):
    """Where a adaptive schedule cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveScheduleCycle:
    """The record of a adaptive schedule cycle and its current status."""

    code: str
    name: str
    tags: list[str]
    null_ratio: float
    source: str
    threshold: float
    model_id: str
    starts_at: int
    status: AdaptiveScheduleCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveScheduleCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveScheduleCycleStatus) -> bool:
        match self.status:
            case AdaptiveScheduleCycleStatus.PROPOSED:
                match next_:
                    case AdaptiveScheduleCycleStatus.APPROVED:
                        return True
                return False
            case AdaptiveScheduleCycleStatus.APPROVED:
                match next_:
                    case AdaptiveScheduleCycleStatus.REJECTED | AdaptiveScheduleCycleStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveScheduleCycleStatus.REJECTED:
                return next_ == AdaptiveScheduleCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveScheduleCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive schedule cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(self.threshold * self.null_ratio, 2)

    def copy(self) -> AdaptiveScheduleCycle:
        return AdaptiveScheduleCycle(
            code=self.code,
            name=self.name,
            tags=self.tags,
            null_ratio=self.null_ratio,
            source=self.source,
            threshold=self.threshold,
            model_id=self.model_id,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_schedule_cycle(code: str, name: str) -> AdaptiveScheduleCycle:
    """Starts a adaptive schedule cycle in status proposed."""
    return AdaptiveScheduleCycle(
        code=code,
        name=name,
        tags=[],
        null_ratio=0.0,
        source="",
        threshold=0.0,
        model_id="",
        starts_at=0,
        status=AdaptiveScheduleCycleStatus.PROPOSED,
    )


class AdaptiveScheduleCycleRule(Protocol):
    """A rule a adaptive schedule cycle must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveScheduleCycle) -> list[str]: ...


@dataclass
class AdaptiveScheduleCycleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AdaptiveScheduleCycle) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AdaptiveScheduleCycleRequiredModelIdRule:
    message: str

    def check(self, item: AdaptiveScheduleCycle) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveScheduleCycleRequiredNameRule:
    message: str

    def check(self, item: AdaptiveScheduleCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveScheduleCycleRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveScheduleCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveScheduleCycleValidator:
    """Runs every rule of a adaptive schedule cycle."""

    rules: list[AdaptiveScheduleCycleRule]

    def validate(self, item: AdaptiveScheduleCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveScheduleCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveScheduleCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_schedule_cycle_validator() -> AdaptiveScheduleCycleValidator:
    return AdaptiveScheduleCycleValidator(
        rules=[AdaptiveScheduleCycleTagsLimitRule(max_count=1000, banned=["lenient"]), AdaptiveScheduleCycleRequiredModelIdRule(message="adaptive schedule cycle needs this field"), AdaptiveScheduleCycleRequiredNameRule(message="adaptive schedule cycle needs this field"), AdaptiveScheduleCycleRequiredCodeRule(message="adaptive schedule cycle needs this field")],
    )


class AdaptiveScheduleCycleStore(Protocol):
    """Keeps adaptive schedule cycles by code."""

    def find(self, code: str) -> AdaptiveScheduleCycle | None: ...

    def save(self, item: AdaptiveScheduleCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveScheduleCycle]: ...


@dataclass
class MemoryAdaptiveScheduleCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveScheduleCycle]
    order: list[str]

    def find(self, code: str) -> AdaptiveScheduleCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveScheduleCycle) -> None:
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

    def list(self) -> list[AdaptiveScheduleCycle]:
        out: list[AdaptiveScheduleCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_schedule_cycle_store() -> AdaptiveScheduleCycleStore:
    return MemoryAdaptiveScheduleCycleStore(items={}, order=[])


@dataclass
class CachedAdaptiveScheduleCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveScheduleCycleStore
    entries: dict[str, AdaptiveScheduleCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveScheduleCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveScheduleCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveScheduleCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveScheduleCycle]:
        return self.inner.list()


def new_cached_adaptive_schedule_cycle_store(
    inner: MemoryAdaptiveScheduleCycleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveScheduleCycleStore:
    return CachedAdaptiveScheduleCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveScheduleCycleQuery:
    """Selects adaptive schedule cycles. Empty fields match all."""

    source: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveScheduleCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveScheduleCycle]) -> list[AdaptiveScheduleCycle]:
        matched: list[AdaptiveScheduleCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_schedule_cycles(
    store: AdaptiveScheduleCycleStore,
    query: AdaptiveScheduleCycleQuery,
) -> list[AdaptiveScheduleCycle]:
    return query.apply(store.list())


class AdaptiveScheduleCycleStep(Protocol):
    """One step of the adaptive schedule cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveScheduleCycle, value: float) -> float: ...


@dataclass
class CapAdaptiveScheduleCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveScheduleCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingAdaptiveScheduleCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveScheduleCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveScheduleCycleThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: AdaptiveScheduleCycle, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentAdaptiveScheduleCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveScheduleCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveScheduleCycleEngine:
    """Runs the adaptive schedule cycle steps in order and keeps a trace of each."""

    steps: list[AdaptiveScheduleCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveScheduleCycle) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveScheduleCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_schedule_cycle_engine() -> AdaptiveScheduleCycleEngine:
    return AdaptiveScheduleCycleEngine(
        steps=[CapAdaptiveScheduleCycleAdjuster(cap=36741.0), RoundingAdaptiveScheduleCycleAdjuster(step=0.25), AdaptiveScheduleCycleThresholdOffsetAdjuster(weight=1.06), PercentAdaptiveScheduleCycleAdjuster(percent=2.5)],
        trace=[],
        floor=2.0,
        ceiling=18995.8,
    )


@dataclass
class AdaptiveScheduleCycleView:
    """How screens and exports show a adaptive schedule cycle."""

    code: str
    name: str
    null_ratio: str
    source: str
    threshold: str
    model_id: str
    starts_at_text: str
    status_label: str


def to_adaptive_schedule_cycle_view(item: AdaptiveScheduleCycle) -> AdaptiveScheduleCycleView:
    return AdaptiveScheduleCycleView(
        code=truncate(item.code, 80),
        name=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        source=item.source,
        threshold=format(item.threshold, ".2f"),
        model_id=item.model_id,
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_schedule_cycle_views(items: list[AdaptiveScheduleCycle]) -> list[AdaptiveScheduleCycleView]:
    views: list[AdaptiveScheduleCycleView] = []
    for item in items:
        views.append(to_adaptive_schedule_cycle_view(item))
    return views


def sum_adaptive_schedule_cycle_view(view: AdaptiveScheduleCycleView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_threshold = float(view.threshold)
    parsed_starts_at = int(view.starts_at_text)
    return parsed_null_ratio + parsed_threshold + float(parsed_starts_at)


@dataclass
class AdaptiveScheduleCycleDesk:
    """Moves adaptive schedule cycles through their life cycle and keeps a journal of what it did."""

    store: AdaptiveScheduleCycleStore
    validator: AdaptiveScheduleCycleValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveScheduleCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schedule cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveScheduleCycleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schedule cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveScheduleCycleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schedule cycle {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_adaptive_schedule_cycle_desk(store: AdaptiveScheduleCycleStore, clock: Clock) -> AdaptiveScheduleCycleDesk:
    return AdaptiveScheduleCycleDesk(
        store=store,
        validator=default_adaptive_schedule_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_schedule_cycle_engine(),
    )


def adaptive_schedule_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_schedule_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_notebook_records_for_cycle(items: list[NotebookRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_adaptive_schedule_cycles_from_record(items: list[NotebookRecord]) -> list[AdaptiveScheduleCycle]:
    out: list[AdaptiveScheduleCycle] = []
    for item in items:
        derived = new_adaptive_schedule_cycle(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_adaptive_schedule_cycle(item: AdaptiveScheduleCycle) -> str:
    return default_notebook_preference_bucket(item.effective_total())
