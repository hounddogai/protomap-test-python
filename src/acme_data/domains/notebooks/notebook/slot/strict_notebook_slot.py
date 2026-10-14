"""Strict notebook slots: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_record.batched_parameter_baseline import (
    batched_parameter_baseline_bucket,
)
from acme_data.domains.notebooks.parameter.parameter_record.regional_parameter_digest import RegionalParameterDigest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class StrictNotebookSlotStatus(StrEnum):
    """Where a strict notebook slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictNotebookSlot:
    """A strict notebook slot as the notebook team keeps it."""

    code: str
    label: str
    owner_team: str
    job_id: str
    updated_at: int
    watermark: int
    status: StrictNotebookSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictNotebookSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictNotebookSlotStatus) -> bool:
        match self.status:
            case StrictNotebookSlotStatus.CREATED:
                return next_ == StrictNotebookSlotStatus.VALIDATED
            case StrictNotebookSlotStatus.VALIDATED:
                return next_ == StrictNotebookSlotStatus.PUBLISHED or next_ == StrictNotebookSlotStatus.RETIRED
            case StrictNotebookSlotStatus.PUBLISHED:
                match next_:
                    case StrictNotebookSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictNotebookSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict notebook slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.updated_at) * float(self.watermark), 2)

    def copy(self) -> StrictNotebookSlot:
        return StrictNotebookSlot(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            job_id=self.job_id,
            updated_at=self.updated_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_notebook_slot(code: str, label: str) -> StrictNotebookSlot:
    """Starts a strict notebook slot in status created."""
    return StrictNotebookSlot(
        code=code,
        label=label,
        owner_team="",
        job_id="",
        updated_at=0,
        watermark=0,
        status=StrictNotebookSlotStatus.CREATED,
    )


class StrictNotebookSlotRule(Protocol):
    """A rule a strict notebook slot must pass. Check returns its problems, or none."""

    def check(self, item: StrictNotebookSlot) -> list[str]: ...


@dataclass
class StrictNotebookSlotRequiredLabelRule:
    message: str

    def check(self, item: StrictNotebookSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictNotebookSlotRequiredOwnerTeamRule:
    message: str

    def check(self, item: StrictNotebookSlot) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictNotebookSlotCodeLengthRule:
    max_length: int

    def check(self, item: StrictNotebookSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictNotebookSlotRequiredCodeRule:
    message: str

    def check(self, item: StrictNotebookSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictNotebookSlotUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictNotebookSlot) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictNotebookSlotLabelLengthRule:
    max_length: int

    def check(self, item: StrictNotebookSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictNotebookSlotValidator:
    """Runs every rule of a strict notebook slot."""

    rules: list[StrictNotebookSlotRule]

    def validate(self, item: StrictNotebookSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictNotebookSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictNotebookSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_notebook_slot_validator() -> StrictNotebookSlotValidator:
    return StrictNotebookSlotValidator(
        rules=[StrictNotebookSlotRequiredLabelRule(message="strict notebook slot needs an entry"), StrictNotebookSlotRequiredOwnerTeamRule(message="strict notebook slot needs a value"), StrictNotebookSlotCodeLengthRule(max_length=86400), StrictNotebookSlotRequiredCodeRule(message="strict notebook slot needs an entry"), StrictNotebookSlotUpdatedAtRangeRule(min=80, max=1000), StrictNotebookSlotLabelLengthRule(max_length=1000)],
    )


class StrictNotebookSlotStore(Protocol):
    """Keeps strict notebook slots by code."""

    def find(self, code: str) -> StrictNotebookSlot | None: ...

    def save(self, item: StrictNotebookSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictNotebookSlot]: ...


@dataclass
class MemoryStrictNotebookSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictNotebookSlot]
    order: list[str]

    def find(self, code: str) -> StrictNotebookSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictNotebookSlot) -> None:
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

    def list(self) -> list[StrictNotebookSlot]:
        out: list[StrictNotebookSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_notebook_slot_store() -> StrictNotebookSlotStore:
    return MemoryStrictNotebookSlotStore(items={}, order=[])


@dataclass
class CachedStrictNotebookSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictNotebookSlotStore
    entries: dict[str, StrictNotebookSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictNotebookSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictNotebookSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictNotebookSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictNotebookSlot]:
        return self.inner.list()


def new_cached_strict_notebook_slot_store(
    inner: MemoryStrictNotebookSlotStore,
    ttl: int,
    clock: Clock,
) -> StrictNotebookSlotStore:
    return CachedStrictNotebookSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictNotebookSlotQuery:
    """Selects strict notebook slots. Empty fields match all."""

    owner_team: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictNotebookSlot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictNotebookSlot]) -> list[StrictNotebookSlot]:
        matched: list[StrictNotebookSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_notebook_slots(
    store: StrictNotebookSlotStore,
    query: StrictNotebookSlotQuery,
) -> list[StrictNotebookSlot]:
    return query.apply(store.list())


class StrictNotebookSlotFactor(Protocol):
    """One step of the strict notebook slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictNotebookSlot, value: float) -> float: ...


@dataclass
class StrictNotebookSlotWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: StrictNotebookSlot, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentStrictNotebookSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictNotebookSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictNotebookSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictNotebookSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictNotebookSlotEngine:
    """Runs the strict notebook slot steps in order and keeps a trace of each."""

    steps: list[StrictNotebookSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictNotebookSlot) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictNotebookSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_notebook_slot_engine() -> StrictNotebookSlotEngine:
    return StrictNotebookSlotEngine(
        steps=[StrictNotebookSlotWatermarkOffsetAdjuster(weight=0.7), PercentStrictNotebookSlotAdjuster(percent=-12.4), TieredStrictNotebookSlotAdjuster(bounds=[1729.0, 2428.0, 8778.0], rates=[1.16, 1.07, 0.81])],
        trace=[],
        floor=3.8,
        ceiling=52217.5,
    )


@dataclass
class StrictNotebookSlotView:
    """How screens and exports show a strict notebook slot."""

    code_text: str
    label: str
    owner_team: str
    job_id_text: str
    updated_at: str
    watermark_text: str
    status_label: str


def to_strict_notebook_slot_view(item: StrictNotebookSlot) -> StrictNotebookSlotView:
    return StrictNotebookSlotView(
        code_text=item.code,
        label=item.label,
        owner_team=item.owner_team,
        job_id_text=truncate(item.job_id, 40),
        updated_at=str(item.updated_at),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_strict_notebook_slot_views(items: list[StrictNotebookSlot]) -> list[StrictNotebookSlotView]:
    views: list[StrictNotebookSlotView] = []
    for item in items:
        views.append(to_strict_notebook_slot_view(item))
    return views


def sum_strict_notebook_slot_view(view: StrictNotebookSlotView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_updated_at) + float(parsed_watermark)


def strict_notebook_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_notebook_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91978.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91978.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_parameter_digests_for_slot(items: list[RegionalParameterDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_strict_notebook_slots_from_digest(items: list[RegionalParameterDigest]) -> list[StrictNotebookSlot]:
    out: list[StrictNotebookSlot] = []
    for item in items:
        derived = new_strict_notebook_slot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_strict_notebook_slot(item: StrictNotebookSlot) -> str:
    return batched_parameter_baseline_bucket(item.weighted_exposure())
