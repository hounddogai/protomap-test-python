"""Capped dimension drafts: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.baseline.global_measure_cycle import GlobalMeasureCycle
from acme_data.domains.semantic.measure.baseline.scheduled_measure_baseline import (
    classify_scheduled_measure_baseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class CappedDimensionDraftStatus(StrEnum):
    """Where a capped dimension draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedDimensionDraft:
    """A capped dimension draft as the dimension team keeps it."""

    code: str
    title: str
    sample_rate: float
    batch_size: int
    floor_value: float
    job_id: str
    revision: int
    unit: str
    status: CappedDimensionDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDimensionDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedDimensionDraftStatus) -> bool:
        match self.status:
            case CappedDimensionDraftStatus.NEW:
                match next_:
                    case CappedDimensionDraftStatus.RUNNING | CappedDimensionDraftStatus.DONE:
                        return True
                return False
            case CappedDimensionDraftStatus.QUEUED:
                return next_ == CappedDimensionDraftStatus.RUNNING
            case CappedDimensionDraftStatus.RUNNING:
                return next_ == CappedDimensionDraftStatus.DONE or next_ == CappedDimensionDraftStatus.FAILED
            case CappedDimensionDraftStatus.DONE:
                match next_:
                    case CappedDimensionDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedDimensionDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped dimension draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'capped dimension draft'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.sample_rate - float(self.revision), 2)

    def copy(self) -> CappedDimensionDraft:
        return CappedDimensionDraft(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            floor_value=self.floor_value,
            job_id=self.job_id,
            revision=self.revision,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_dimension_draft(code: str, title: str) -> CappedDimensionDraft:
    """Starts a capped dimension draft in status new."""
    return CappedDimensionDraft(
        code=code,
        title=title,
        sample_rate=0.0,
        batch_size=0,
        floor_value=0.0,
        job_id="",
        revision=0,
        unit="",
        status=CappedDimensionDraftStatus.NEW,
    )


class CappedDimensionDraftRule(Protocol):
    """A rule a capped dimension draft must pass. Check returns its problems, or none."""

    def check(self, item: CappedDimensionDraft) -> list[str]: ...


@dataclass
class CappedDimensionDraftFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CappedDimensionDraft) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedDimensionDraftUnitLengthRule:
    max_length: int

    def check(self, item: CappedDimensionDraft) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDimensionDraftBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CappedDimensionDraft) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedDimensionDraftRequiredTitleRule:
    message: str

    def check(self, item: CappedDimensionDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDimensionDraftValidator:
    """Runs every rule of a capped dimension draft."""

    rules: list[CappedDimensionDraftRule]

    def validate(self, item: CappedDimensionDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedDimensionDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDimensionDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_dimension_draft_validator() -> CappedDimensionDraftValidator:
    return CappedDimensionDraftValidator(
        rules=[CappedDimensionDraftFloorValueRangeRule(min=9.9, max=2243.4), CappedDimensionDraftUnitLengthRule(max_length=3600), CappedDimensionDraftBatchSizeRangeRule(min=16, max=64), CappedDimensionDraftRequiredTitleRule(message="capped dimension draft needs a value")],
    )


class CappedDimensionDraftStore(Protocol):
    """Keeps capped dimension drafts by code."""

    def find(self, code: str) -> CappedDimensionDraft | None: ...

    def save(self, item: CappedDimensionDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDimensionDraft]: ...


@dataclass
class MemoryCappedDimensionDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDimensionDraft]
    order: list[str]

    def find(self, code: str) -> CappedDimensionDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDimensionDraft) -> None:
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

    def list(self) -> list[CappedDimensionDraft]:
        out: list[CappedDimensionDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_dimension_draft_store() -> CappedDimensionDraftStore:
    return MemoryCappedDimensionDraftStore(items={}, order=[])


@dataclass
class CachedCappedDimensionDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDimensionDraftStore
    entries: dict[str, CappedDimensionDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDimensionDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDimensionDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDimensionDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDimensionDraft]:
        return self.inner.list()


def new_cached_capped_dimension_draft_store(
    inner: MemoryCappedDimensionDraftStore,
    ttl: int,
    clock: Clock,
) -> CappedDimensionDraftStore:
    return CachedCappedDimensionDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDimensionDraftQuery:
    """Selects capped dimension drafts. Empty fields match all."""

    unit: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDimensionDraft) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDimensionDraft]) -> list[CappedDimensionDraft]:
        matched: list[CappedDimensionDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_dimension_drafts(
    store: CappedDimensionDraftStore,
    query: CappedDimensionDraftQuery,
) -> list[CappedDimensionDraft]:
    return query.apply(store.list())


@dataclass
class CappedDimensionDraftView:
    """How screens and exports show a capped dimension draft."""

    code: str
    title: str
    sample_rate_text: str
    batch_size: str
    floor_value_text: str
    job_id: str
    revision: str
    unit_text: str
    status_label: str


def to_capped_dimension_draft_view(item: CappedDimensionDraft) -> CappedDimensionDraftView:
    return CappedDimensionDraftView(
        code=truncate(item.code, 80),
        title=truncate(item.title, 64),
        sample_rate_text=format(item.sample_rate, ".2f"),
        batch_size=str(item.batch_size),
        floor_value_text=format(item.floor_value, ".2f"),
        job_id=item.job_id,
        revision=str(item.revision),
        unit_text=truncate(item.unit, 64),
        status_label=f"{item.status}".upper(),
    )


def to_capped_dimension_draft_views(items: list[CappedDimensionDraft]) -> list[CappedDimensionDraftView]:
    views: list[CappedDimensionDraftView] = []
    for item in items:
        views.append(to_capped_dimension_draft_view(item))
    return views


def sum_capped_dimension_draft_view(view: CappedDimensionDraftView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_batch_size = int(view.batch_size)
    parsed_floor_value = float(view.floor_value_text)
    return parsed_sample_rate + float(parsed_batch_size) + parsed_floor_value


def normalize_capped_dimension_draft_code(code: str) -> str:
    """Puts a capped dimension draft code in its canonical CDD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CDD-"):
        return clean
    return f"CDD-{clean.replace(' ', '-')}"


def capped_dimension_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_dimension_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_global_measure_cycles_for_draft(items: list[GlobalMeasureCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_capped_dimension_drafts_from_cycle(items: list[GlobalMeasureCycle]) -> list[CappedDimensionDraft]:
    out: list[CappedDimensionDraft] = []
    for item in items:
        derived = new_capped_dimension_draft(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_capped_dimension_draft(item: CappedDimensionDraft) -> str:
    return classify_scheduled_measure_baseline(item.weighted_value())
