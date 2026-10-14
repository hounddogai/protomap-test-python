"""Capped join path entries: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.entry.lenient_dimension_plan import (
    LenientDimensionPlan,
    normalize_lenient_dimension_plan_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedJoinPathEntryStatus(StrEnum):
    """Where a capped join path entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedJoinPathEntry:
    """The record of a capped join path entry and its current status."""

    code: str
    name: str
    attempts: int
    sample_rate: float
    rate: float
    ceiling: float
    ratio: float
    partition: str
    model_id: str
    status: CappedJoinPathEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedJoinPathEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedJoinPathEntryStatus) -> bool:
        match self.status:
            case CappedJoinPathEntryStatus.IDLE:
                match next_:
                    case CappedJoinPathEntryStatus.WARMING:
                        return True
                return False
            case CappedJoinPathEntryStatus.WARMING:
                match next_:
                    case CappedJoinPathEntryStatus.READY | CappedJoinPathEntryStatus.DRAINING:
                        return True
                return False
            case CappedJoinPathEntryStatus.READY:
                match next_:
                    case CappedJoinPathEntryStatus.DRAINING | CappedJoinPathEntryStatus.STOPPED:
                        return True
                return False
            case CappedJoinPathEntryStatus.DRAINING:
                return next_ == CappedJoinPathEntryStatus.STOPPED
        return False

    def move_to(self, next_: CappedJoinPathEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped join path entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped join path entry'} {self.code}"

    def projected_value(self) -> float:
        return round(self.rate - self.ceiling, 2)

    def copy(self) -> CappedJoinPathEntry:
        return CappedJoinPathEntry(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            sample_rate=self.sample_rate,
            rate=self.rate,
            ceiling=self.ceiling,
            ratio=self.ratio,
            partition=self.partition,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_join_path_entry(code: str, name: str) -> CappedJoinPathEntry:
    """Starts a capped join path entry in status idle."""
    return CappedJoinPathEntry(
        code=code,
        name=name,
        attempts=0,
        sample_rate=0.0,
        rate=0.0,
        ceiling=0.0,
        ratio=0.0,
        partition="",
        model_id="",
        status=CappedJoinPathEntryStatus.IDLE,
    )


class CappedJoinPathEntryRule(Protocol):
    """A rule a capped join path entry must pass. Check returns its problems, or none."""

    def check(self, item: CappedJoinPathEntry) -> list[str]: ...


@dataclass
class CappedJoinPathEntryModelIdLengthRule:
    max_length: int

    def check(self, item: CappedJoinPathEntry) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedJoinPathEntryAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: CappedJoinPathEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is expired"]
        return []


@dataclass
class CappedJoinPathEntryRequiredModelIdRule:
    message: str

    def check(self, item: CappedJoinPathEntry) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedJoinPathEntryRequiredPartitionRule:
    message: str

    def check(self, item: CappedJoinPathEntry) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedJoinPathEntryRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedJoinPathEntry) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedJoinPathEntryNameLengthRule:
    max_length: int

    def check(self, item: CappedJoinPathEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedJoinPathEntryValidator:
    """Runs every rule of a capped join path entry."""

    rules: list[CappedJoinPathEntryRule]

    def validate(self, item: CappedJoinPathEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedJoinPathEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedJoinPathEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_join_path_entry_validator() -> CappedJoinPathEntryValidator:
    return CappedJoinPathEntryValidator(
        rules=[CappedJoinPathEntryModelIdLengthRule(max_length=120), CappedJoinPathEntryAllowedModelIdRule(allowed=[]), CappedJoinPathEntryRequiredModelIdRule(message="capped join path entry needs this field"), CappedJoinPathEntryRequiredPartitionRule(message="capped join path entry needs an entry"), CappedJoinPathEntryRateRangeRule(min=9.0, max=185.9), CappedJoinPathEntryNameLengthRule(max_length=255)],
    )


class CappedJoinPathEntryStore(Protocol):
    """Keeps capped join path entries by code."""

    def find(self, code: str) -> CappedJoinPathEntry | None: ...

    def save(self, item: CappedJoinPathEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedJoinPathEntry]: ...


@dataclass
class MemoryCappedJoinPathEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedJoinPathEntry]
    order: list[str]

    def find(self, code: str) -> CappedJoinPathEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedJoinPathEntry) -> None:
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

    def list(self) -> list[CappedJoinPathEntry]:
        out: list[CappedJoinPathEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_join_path_entry_store() -> CappedJoinPathEntryStore:
    return MemoryCappedJoinPathEntryStore(items={}, order=[])


@dataclass
class CachedCappedJoinPathEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedJoinPathEntryStore
    entries: dict[str, CappedJoinPathEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedJoinPathEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedJoinPathEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedJoinPathEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedJoinPathEntry]:
        return self.inner.list()


def new_cached_capped_join_path_entry_store(
    inner: MemoryCappedJoinPathEntryStore,
    ttl: int,
    clock: Clock,
) -> CappedJoinPathEntryStore:
    return CachedCappedJoinPathEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedJoinPathEntryQuery:
    """Selects capped join path entries. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedJoinPathEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedJoinPathEntry]) -> list[CappedJoinPathEntry]:
        matched: list[CappedJoinPathEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_join_path_entries(
    store: CappedJoinPathEntryStore,
    query: CappedJoinPathEntryQuery,
) -> list[CappedJoinPathEntry]:
    return query.apply(store.list())


@dataclass
class CappedJoinPathEntryView:
    """How screens and exports show a capped join path entry."""

    code: str
    name: str
    attempts_text: str
    sample_rate: str
    rate: str
    ceiling: str
    ratio_text: str
    partition: str
    model_id_text: str
    status_label: str


def to_capped_join_path_entry_view(item: CappedJoinPathEntry) -> CappedJoinPathEntryView:
    return CappedJoinPathEntryView(
        code=item.code,
        name=item.name,
        attempts_text=str(item.attempts),
        sample_rate=format(item.sample_rate, ".2f"),
        rate=format(item.rate, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        partition=truncate(item.partition, 40),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_capped_join_path_entry_views(items: list[CappedJoinPathEntry]) -> list[CappedJoinPathEntryView]:
    views: list[CappedJoinPathEntryView] = []
    for item in items:
        views.append(to_capped_join_path_entry_view(item))
    return views


def sum_capped_join_path_entry_view(view: CappedJoinPathEntryView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_rate = float(view.rate)
    return float(parsed_attempts) + parsed_sample_rate + parsed_rate


def probe_capped_join_path_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-join-path-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_join_path_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_lenient_dimension_plans_for_entry(items: list[LenientDimensionPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_capped_join_path_entries_from_plan(items: list[LenientDimensionPlan]) -> list[CappedJoinPathEntry]:
    out: list[CappedJoinPathEntry] = []
    for item in items:
        derived = new_capped_join_path_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_capped_join_path_entry(item: CappedJoinPathEntry) -> str:
    return normalize_lenient_dimension_plan_code(item.code)
