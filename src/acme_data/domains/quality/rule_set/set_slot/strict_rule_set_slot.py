"""Strict rule set slots: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictRuleSetSlotStatus(StrEnum):
    """Where a strict rule set slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictRuleSetSlot:
    """One strict rule set slot, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    external_ref: str
    visible: bool
    status: StrictRuleSetSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRuleSetSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictRuleSetSlotStatus) -> bool:
        match self.status:
            case StrictRuleSetSlotStatus.REQUESTED:
                match next_:
                    case StrictRuleSetSlotStatus.GRANTED:
                        return True
                return False
            case StrictRuleSetSlotStatus.GRANTED:
                match next_:
                    case StrictRuleSetSlotStatus.REVOKED | StrictRuleSetSlotStatus.EXPIRED:
                        return True
                return False
            case StrictRuleSetSlotStatus.REVOKED:
                return next_ == StrictRuleSetSlotStatus.EXPIRED
        return False

    def move_to(self, next_: StrictRuleSetSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict rule set slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict rule set slot'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> StrictRuleSetSlot:
        return StrictRuleSetSlot(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            external_ref=self.external_ref,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_rule_set_slot(code: str, title: str) -> StrictRuleSetSlot:
    """Starts a strict rule set slot in status requested."""
    return StrictRuleSetSlot(
        code=code,
        title=title,
        quantity=0,
        external_ref="",
        visible=False,
        status=StrictRuleSetSlotStatus.REQUESTED,
    )


class StrictRuleSetSlotStore(Protocol):
    """Keeps strict rule set slots by code."""

    def find(self, code: str) -> StrictRuleSetSlot | None: ...

    def save(self, item: StrictRuleSetSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictRuleSetSlot]: ...


@dataclass
class MemoryStrictRuleSetSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictRuleSetSlot]
    order: list[str]

    def find(self, code: str) -> StrictRuleSetSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictRuleSetSlot) -> None:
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

    def list(self) -> list[StrictRuleSetSlot]:
        out: list[StrictRuleSetSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_rule_set_slot_store() -> StrictRuleSetSlotStore:
    return MemoryStrictRuleSetSlotStore(items={}, order=[])


@dataclass
class CachedStrictRuleSetSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictRuleSetSlotStore
    entries: dict[str, StrictRuleSetSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictRuleSetSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictRuleSetSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictRuleSetSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictRuleSetSlot]:
        return self.inner.list()


def new_cached_strict_rule_set_slot_store(
    inner: MemoryStrictRuleSetSlotStore,
    ttl: int,
    clock: Clock,
) -> StrictRuleSetSlotStore:
    return CachedStrictRuleSetSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StrictRuleSetSlotQuery:
    """Selects strict rule set slots. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictRuleSetSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictRuleSetSlot]) -> list[StrictRuleSetSlot]:
        matched: list[StrictRuleSetSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_rule_set_slots(
    store: StrictRuleSetSlotStore,
    query: StrictRuleSetSlotQuery,
) -> list[StrictRuleSetSlot]:
    return query.apply(store.list())


class StrictRuleSetSlotStep(Protocol):
    """One step of the strict rule set slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictRuleSetSlot, value: float) -> float: ...


@dataclass
class StrictRuleSetSlotQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: StrictRuleSetSlot, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class MinimumStrictRuleSetSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictRuleSetSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStrictRuleSetSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictRuleSetSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictRuleSetSlotEngine:
    """Runs the strict rule set slot steps in order and keeps a trace of each."""

    steps: list[StrictRuleSetSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictRuleSetSlot) -> float:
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

    def evaluate_all(self, items: list[StrictRuleSetSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_rule_set_slot_engine(flags: Registry) -> StrictRuleSetSlotEngine:
    return StrictRuleSetSlotEngine(
        steps=[StrictRuleSetSlotQuantityOffsetAdjuster(weight=1.09), MinimumStrictRuleSetSlotAdjuster(minimum=21.3), FlaggedStrictRuleSetSlotAdjuster(flags=flags, flag="strict-rule-set-slot-default", percent=4.8)],
        trace=[],
        floor=2.4,
        ceiling=37227.9,
    )


@dataclass
class StrictRuleSetSlotView:
    """How screens and exports show a strict rule set slot."""

    code_text: str
    title: str
    quantity_text: str
    external_ref: str
    visible: str
    status_label: str


def to_strict_rule_set_slot_view(item: StrictRuleSetSlot) -> StrictRuleSetSlotView:
    return StrictRuleSetSlotView(
        code_text=item.code,
        title=item.title,
        quantity_text=str(item.quantity),
        external_ref=item.external_ref,
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_strict_rule_set_slot_views(items: list[StrictRuleSetSlot]) -> list[StrictRuleSetSlotView]:
    views: list[StrictRuleSetSlotView] = []
    for item in items:
        views.append(to_strict_rule_set_slot_view(item))
    return views


def sum_strict_rule_set_slot_view(view: StrictRuleSetSlotView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class StrictRuleSetSlotReport:
    """Totals of strict rule set slots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_strict_rule_set_slot_report(
    title: str,
    items: list[StrictRuleSetSlot],
    clock: Clock,
) -> StrictRuleSetSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictRuleSetSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_rule_set_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_rule_set_slot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_strict_rule_set_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_strict_rule_set_slot_code(code: str) -> str:
    """Puts a strict rule set slot code in its canonical SRSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRSS-"):
        return clean
    return f"SRSS-{clean.replace(' ', '-')}"
