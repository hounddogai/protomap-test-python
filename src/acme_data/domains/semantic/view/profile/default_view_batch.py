"""Default view batches: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultViewBatchStatus(StrEnum):
    """Where a default view batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultViewBatch:
    """One default view batch, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    phone: str
    active: bool
    attributes: dict[str, str]
    column: str
    status: DefaultViewBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultViewBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultViewBatchStatus) -> bool:
        match self.status:
            case DefaultViewBatchStatus.PROPOSED:
                return next_ == DefaultViewBatchStatus.WITHDRAWN
            case DefaultViewBatchStatus.APPROVED:
                match next_:
                    case DefaultViewBatchStatus.REJECTED | DefaultViewBatchStatus.WITHDRAWN:
                        return True
                return False
            case DefaultViewBatchStatus.REJECTED:
                return next_ == DefaultViewBatchStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultViewBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default view batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> DefaultViewBatch:
        return DefaultViewBatch(
            code=self.code,
            name=self.name,
            discount=self.discount,
            phone=self.phone,
            active=self.active,
            attributes=self.attributes,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_view_batch(code: str, name: str) -> DefaultViewBatch:
    """Starts a default view batch in status proposed."""
    return DefaultViewBatch(
        code=code,
        name=name,
        discount=0.0,
        phone="",
        active=False,
        attributes={},
        column="",
        status=DefaultViewBatchStatus.PROPOSED,
    )


class DefaultViewBatchStore(Protocol):
    """Keeps default view batches by code."""

    def find(self, code: str) -> DefaultViewBatch | None: ...

    def save(self, item: DefaultViewBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultViewBatch]: ...


@dataclass
class MemoryDefaultViewBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultViewBatch]
    order: list[str]

    def find(self, code: str) -> DefaultViewBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultViewBatch) -> None:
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

    def list(self) -> list[DefaultViewBatch]:
        out: list[DefaultViewBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_view_batch_store() -> DefaultViewBatchStore:
    return MemoryDefaultViewBatchStore(items={}, order=[])


@dataclass
class CachedDefaultViewBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultViewBatchStore
    entries: dict[str, DefaultViewBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultViewBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultViewBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultViewBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultViewBatch]:
        return self.inner.list()


def new_cached_default_view_batch_store(
    inner: MemoryDefaultViewBatchStore,
    ttl: int,
    clock: Clock,
) -> DefaultViewBatchStore:
    return CachedDefaultViewBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DefaultViewBatchQuery:
    """Selects default view batches. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultViewBatch) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultViewBatch]) -> list[DefaultViewBatch]:
        matched: list[DefaultViewBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_view_batches(store: DefaultViewBatchStore, query: DefaultViewBatchQuery) -> list[DefaultViewBatch]:
    return query.apply(store.list())


class DefaultViewBatchStep(Protocol):
    """One step of the default view batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultViewBatch, value: float) -> float: ...


@dataclass
class RoundingDefaultViewBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultViewBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultViewBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultViewBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultViewBatchDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: DefaultViewBatch, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class CapDefaultViewBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultViewBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameDefaultViewBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultViewBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultViewBatchEngine:
    """Runs the default view batch steps in order and keeps a trace of each."""

    steps: list[DefaultViewBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultViewBatch) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DefaultViewBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_view_batch_engine(flags: Registry) -> DefaultViewBatchEngine:
    return DefaultViewBatchEngine(
        steps=[RoundingDefaultViewBatchAdjuster(step=0.05), FlaggedDefaultViewBatchAdjuster(flags=flags, flag="default-view-batch-seasonal", percent=0.9), DefaultViewBatchDiscountOffsetAdjuster(weight=1.05), CapDefaultViewBatchAdjuster(cap=21042.0), NameDefaultViewBatchAdjuster(factors={"retail": 0.96, "central": 1.33, "east": 1.37})],
        trace=[],
        floor=4.4,
        ceiling=96960.9,
    )


@dataclass
class DefaultViewBatchView:
    """How screens and exports show a default view batch."""

    code: str
    name: str
    discount_text: str
    phone: str
    active: str
    column: str
    status_label: str


def to_default_view_batch_view(item: DefaultViewBatch) -> DefaultViewBatchView:
    return DefaultViewBatchView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 40),
        discount_text=format(item.discount, ".2f"),
        phone=item.phone,
        active=f"{item.active}",
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_default_view_batch_views(items: list[DefaultViewBatch]) -> list[DefaultViewBatchView]:
    views: list[DefaultViewBatchView] = []
    for item in items:
        views.append(to_default_view_batch_view(item))
    return views


def sum_default_view_batch_view(view: DefaultViewBatchView) -> float:
    parsed_discount = float(view.discount_text)
    return parsed_discount


@dataclass
class DefaultViewBatchReport:
    """Totals of default view batches by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_default_view_batch_report(
    title: str,
    items: list[DefaultViewBatch],
    clock: Clock,
) -> DefaultViewBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultViewBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_view_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76418.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76418.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_view_batch(score: float) -> str:
    """Names the band a default view batch score falls in."""
    if score < 9.3:
        return "critical"
    if score < 16.5:
        return "high"
    return "ok"


def default_view_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
