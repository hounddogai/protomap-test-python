"""Primary budget notices: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.draft.adaptive_idle_cluster_draft import (
    AdaptiveIdleClusterDraft,
    adaptive_idle_cluster_draft_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryBudgetNoticeStatus(StrEnum):
    """Where a primary budget notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryBudgetNotice:
    """The record of a primary budget notice and its current status."""

    code: str
    label: str
    pinned: bool
    tags: list[str]
    summary: str
    rate: float
    unit: str
    expires_at: int
    status: PrimaryBudgetNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBudgetNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryBudgetNoticeStatus) -> bool:
        match self.status:
            case PrimaryBudgetNoticeStatus.IDLE:
                match next_:
                    case PrimaryBudgetNoticeStatus.STOPPED:
                        return True
                return False
            case PrimaryBudgetNoticeStatus.WARMING:
                return next_ == PrimaryBudgetNoticeStatus.READY or next_ == PrimaryBudgetNoticeStatus.STOPPED
            case PrimaryBudgetNoticeStatus.READY:
                return next_ == PrimaryBudgetNoticeStatus.DRAINING or next_ == PrimaryBudgetNoticeStatus.STOPPED
            case PrimaryBudgetNoticeStatus.DRAINING:
                match next_:
                    case PrimaryBudgetNoticeStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryBudgetNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary budget notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary budget notice'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(self.rate * float(self.expires_at), 2)

    def copy(self) -> PrimaryBudgetNotice:
        return PrimaryBudgetNotice(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            tags=self.tags,
            summary=self.summary,
            rate=self.rate,
            unit=self.unit,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_budget_notice(code: str, label: str) -> PrimaryBudgetNotice:
    """Starts a primary budget notice in status idle."""
    return PrimaryBudgetNotice(
        code=code,
        label=label,
        pinned=False,
        tags=[],
        summary="",
        rate=0.0,
        unit="",
        expires_at=0,
        status=PrimaryBudgetNoticeStatus.IDLE,
    )


class PrimaryBudgetNoticeRule(Protocol):
    """A rule a primary budget notice must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryBudgetNotice) -> list[str]: ...


@dataclass
class PrimaryBudgetNoticeLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryBudgetNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBudgetNoticeRequiredLabelRule:
    message: str

    def check(self, item: PrimaryBudgetNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryBudgetNoticeRequiredCodeRule:
    message: str

    def check(self, item: PrimaryBudgetNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryBudgetNoticeValidator:
    """Runs every rule of a primary budget notice."""

    rules: list[PrimaryBudgetNoticeRule]

    def validate(self, item: PrimaryBudgetNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryBudgetNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryBudgetNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_budget_notice_validator() -> PrimaryBudgetNoticeValidator:
    return PrimaryBudgetNoticeValidator(
        rules=[PrimaryBudgetNoticeLabelLengthRule(max_length=16), PrimaryBudgetNoticeRequiredLabelRule(message="primary budget notice needs an entry"), PrimaryBudgetNoticeRequiredCodeRule(message="primary budget notice needs a value")],
    )


class PrimaryBudgetNoticeStore(Protocol):
    """Keeps primary budget notices by code."""

    def find(self, code: str) -> PrimaryBudgetNotice | None: ...

    def save(self, item: PrimaryBudgetNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryBudgetNotice]: ...


@dataclass
class MemoryPrimaryBudgetNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryBudgetNotice]
    order: list[str]

    def find(self, code: str) -> PrimaryBudgetNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryBudgetNotice) -> None:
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

    def list(self) -> list[PrimaryBudgetNotice]:
        out: list[PrimaryBudgetNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_budget_notice_store() -> PrimaryBudgetNoticeStore:
    return MemoryPrimaryBudgetNoticeStore(items={}, order=[])


@dataclass
class CachedPrimaryBudgetNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryBudgetNoticeStore
    entries: dict[str, PrimaryBudgetNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryBudgetNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryBudgetNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryBudgetNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryBudgetNotice]:
        return self.inner.list()


def new_cached_primary_budget_notice_store(
    inner: MemoryPrimaryBudgetNoticeStore,
    ttl: int,
    clock: Clock,
) -> PrimaryBudgetNoticeStore:
    return CachedPrimaryBudgetNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryBudgetNoticeQuery:
    """Selects primary budget notices. Empty fields match all."""

    unit: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryBudgetNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryBudgetNotice]) -> list[PrimaryBudgetNotice]:
        matched: list[PrimaryBudgetNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_budget_notices(
    store: PrimaryBudgetNoticeStore,
    query: PrimaryBudgetNoticeQuery,
) -> list[PrimaryBudgetNotice]:
    return query.apply(store.list())


class PrimaryBudgetNoticeFactor(Protocol):
    """One step of the primary budget notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryBudgetNotice, value: float) -> float: ...


@dataclass
class RoundingPrimaryBudgetNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryBudgetNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitPrimaryBudgetNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PrimaryBudgetNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimaryBudgetNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryBudgetNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryBudgetNoticeEngine:
    """Runs the primary budget notice steps in order and keeps a trace of each."""

    steps: list[PrimaryBudgetNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryBudgetNotice) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryBudgetNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_budget_notice_engine() -> PrimaryBudgetNoticeEngine:
    return PrimaryBudgetNoticeEngine(
        steps=[RoundingPrimaryBudgetNoticeAdjuster(step=0.1), UnitPrimaryBudgetNoticeAdjuster(factors={"west": 1.14}), MinimumPrimaryBudgetNoticeAdjuster(minimum=26.8)],
        trace=[],
        floor=1.3,
        ceiling=74102.6,
    )


def merge_primary_budget_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_budget_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_idle_cluster_drafts_for_notice(items: list[AdaptiveIdleClusterDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_primary_budget_notices_from_draft(items: list[AdaptiveIdleClusterDraft]) -> list[PrimaryBudgetNotice]:
    out: list[PrimaryBudgetNotice] = []
    for item in items:
        derived = new_primary_budget_notice(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_primary_budget_notice(item: PrimaryBudgetNotice) -> float:
    return adaptive_idle_cluster_draft_weight(7, True)
