"""Default warehouse credit summaries: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultWarehouseCreditSummaryStatus(StrEnum):
    """Where a default warehouse credit summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultWarehouseCreditSummary:
    """One default warehouse credit summary, with what the planners need to act on it."""

    code: str
    label: str
    ceiling: float
    sequence: int
    updated_at: int
    summary: str
    maximum: float
    attributes: dict[str, str]
    grace_days: int
    floor_value: float
    status: DefaultWarehouseCreditSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultWarehouseCreditSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultWarehouseCreditSummaryStatus) -> bool:
        match self.status:
            case DefaultWarehouseCreditSummaryStatus.OPEN:
                return next_ == DefaultWarehouseCreditSummaryStatus.IN_REVIEW or next_ == DefaultWarehouseCreditSummaryStatus.REOPENED
            case DefaultWarehouseCreditSummaryStatus.IN_REVIEW:
                match next_:
                    case DefaultWarehouseCreditSummaryStatus.REOPENED:
                        return True
                return False
            case DefaultWarehouseCreditSummaryStatus.RESOLVED:
                return next_ == DefaultWarehouseCreditSummaryStatus.REOPENED or next_ == DefaultWarehouseCreditSummaryStatus.ARCHIVED
            case DefaultWarehouseCreditSummaryStatus.REOPENED:
                return next_ == DefaultWarehouseCreditSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultWarehouseCreditSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default warehouse credit summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default warehouse credit summary'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.updated_at) - self.maximum, 2)

    def copy(self) -> DefaultWarehouseCreditSummary:
        return DefaultWarehouseCreditSummary(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            sequence=self.sequence,
            updated_at=self.updated_at,
            summary=self.summary,
            maximum=self.maximum,
            attributes=self.attributes,
            grace_days=self.grace_days,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_warehouse_credit_summary(code: str, label: str) -> DefaultWarehouseCreditSummary:
    """Starts a default warehouse credit summary in status open."""
    return DefaultWarehouseCreditSummary(
        code=code,
        label=label,
        ceiling=0.0,
        sequence=0,
        updated_at=0,
        summary="",
        maximum=0.0,
        attributes={},
        grace_days=0,
        floor_value=0.0,
        status=DefaultWarehouseCreditSummaryStatus.OPEN,
    )


class DefaultWarehouseCreditSummaryStore(Protocol):
    """Keeps default warehouse credit summaries by code."""

    def find(self, code: str) -> DefaultWarehouseCreditSummary | None: ...

    def save(self, item: DefaultWarehouseCreditSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultWarehouseCreditSummary]: ...


@dataclass
class MemoryDefaultWarehouseCreditSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultWarehouseCreditSummary]
    order: list[str]

    def find(self, code: str) -> DefaultWarehouseCreditSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultWarehouseCreditSummary) -> None:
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

    def list(self) -> list[DefaultWarehouseCreditSummary]:
        out: list[DefaultWarehouseCreditSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_warehouse_credit_summary_store() -> DefaultWarehouseCreditSummaryStore:
    return MemoryDefaultWarehouseCreditSummaryStore(items={}, order=[])


@dataclass
class CachedDefaultWarehouseCreditSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultWarehouseCreditSummaryStore
    entries: dict[str, DefaultWarehouseCreditSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultWarehouseCreditSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultWarehouseCreditSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultWarehouseCreditSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultWarehouseCreditSummary]:
        return self.inner.list()


def new_cached_default_warehouse_credit_summary_store(
    inner: MemoryDefaultWarehouseCreditSummaryStore,
    ttl: int,
    clock: Clock,
) -> DefaultWarehouseCreditSummaryStore:
    return CachedDefaultWarehouseCreditSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultWarehouseCreditSummaryQuery:
    """Selects default warehouse credit summaries. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultWarehouseCreditSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultWarehouseCreditSummary]) -> list[DefaultWarehouseCreditSummary]:
        matched: list[DefaultWarehouseCreditSummary] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_warehouse_credit_summaries(
    store: DefaultWarehouseCreditSummaryStore,
    query: DefaultWarehouseCreditSummaryQuery,
) -> list[DefaultWarehouseCreditSummary]:
    return query.apply(store.list())


class DefaultWarehouseCreditSummaryFactor(Protocol):
    """One step of the default warehouse credit summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultWarehouseCreditSummary, value: float) -> float: ...


@dataclass
class DefaultWarehouseCreditSummaryFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: DefaultWarehouseCreditSummary, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class LabelDefaultWarehouseCreditSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultWarehouseCreditSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultWarehouseCreditSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultWarehouseCreditSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultWarehouseCreditSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultWarehouseCreditSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultWarehouseCreditSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultWarehouseCreditSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultWarehouseCreditSummaryEngine:
    """Runs the default warehouse credit summary steps in order and keeps a trace of each."""

    steps: list[DefaultWarehouseCreditSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultWarehouseCreditSummary) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultWarehouseCreditSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_warehouse_credit_summary_engine(flags: Registry) -> DefaultWarehouseCreditSummaryEngine:
    return DefaultWarehouseCreditSummaryEngine(
        steps=[DefaultWarehouseCreditSummaryFloorValueOffsetAdjuster(weight=0.5), LabelDefaultWarehouseCreditSummaryAdjuster(factors={"central": 1.32, "retail": 1.0}), RoundingDefaultWarehouseCreditSummaryAdjuster(step=1.0), PercentDefaultWarehouseCreditSummaryAdjuster(percent=14.1), FlaggedDefaultWarehouseCreditSummaryAdjuster(flags=flags, flag="default-warehouse-credit-summary-manual", percent=-9.1)],
        trace=[],
        floor=4.8,
        ceiling=70326.6,
    )


def normalize_default_warehouse_credit_summary_code(code: str) -> str:
    """Puts a default warehouse credit summary code in its canonical DWCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DWCS-"):
        return clean
    return f"DWCS-{clean.replace(' ', '-')}"


def default_warehouse_credit_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_warehouse_credit_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-warehouse-credit-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
