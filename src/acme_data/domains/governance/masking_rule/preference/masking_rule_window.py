"""Masking rule windows: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.schedule.purpose_schedule import PurposeSchedule, purpose_schedule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class MaskingRuleWindowStatus(StrEnum):
    """Where a masking rule window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MaskingRuleWindow:
    """A masking rule window. Its code is unique within a tenant."""

    code: str
    title: str
    updated_at: int
    minimum: float
    margin: float
    status: MaskingRuleWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleWindowStatus) -> bool:
        match self.status:
            case MaskingRuleWindowStatus.PROPOSED:
                return next_ == MaskingRuleWindowStatus.WITHDRAWN
            case MaskingRuleWindowStatus.APPROVED:
                match next_:
                    case MaskingRuleWindowStatus.WITHDRAWN:
                        return True
                return False
            case MaskingRuleWindowStatus.REJECTED:
                return next_ == MaskingRuleWindowStatus.WITHDRAWN
        return False

    def move_to(self, next_: MaskingRuleWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(self.minimum + float(self.updated_at), 2)

    def copy(self) -> MaskingRuleWindow:
        return MaskingRuleWindow(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            minimum=self.minimum,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_masking_rule_window(code: str, title: str) -> MaskingRuleWindow:
    """Starts a masking rule window in status proposed."""
    return MaskingRuleWindow(
        code=code,
        title=title,
        updated_at=0,
        minimum=0.0,
        margin=0.0,
        status=MaskingRuleWindowStatus.PROPOSED,
    )


class MaskingRuleWindowStore(Protocol):
    """Keeps masking rule windows by code."""

    def find(self, code: str) -> MaskingRuleWindow | None: ...

    def save(self, item: MaskingRuleWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleWindow]: ...


@dataclass
class MemoryMaskingRuleWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleWindow]
    order: list[str]

    def find(self, code: str) -> MaskingRuleWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleWindow) -> None:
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

    def list(self) -> list[MaskingRuleWindow]:
        out: list[MaskingRuleWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_window_store() -> MaskingRuleWindowStore:
    return MemoryMaskingRuleWindowStore(items={}, order=[])


@dataclass
class CachedMaskingRuleWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleWindowStore
    entries: dict[str, MaskingRuleWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleWindow]:
        return self.inner.list()


def new_cached_masking_rule_window_store(
    inner: MemoryMaskingRuleWindowStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleWindowStore:
    return CachedMaskingRuleWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleWindowQuery:
    """Selects masking rule windows. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleWindow]) -> list[MaskingRuleWindow]:
        matched: list[MaskingRuleWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_windows(
    store: MaskingRuleWindowStore,
    query: MaskingRuleWindowQuery,
) -> list[MaskingRuleWindow]:
    return query.apply(store.list())


class MaskingRuleWindowStep(Protocol):
    """One step of the masking rule window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleWindow, value: float) -> float: ...


@dataclass
class FlaggedMaskingRuleWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MaskingRuleWindowMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: MaskingRuleWindow, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class PercentMaskingRuleWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMaskingRuleWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MaskingRuleWindowEngine:
    """Runs the masking rule window steps in order and keeps a trace of each."""

    steps: list[MaskingRuleWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MaskingRuleWindow) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_masking_rule_window_engine(flags: Registry) -> MaskingRuleWindowEngine:
    return MaskingRuleWindowEngine(
        steps=[FlaggedMaskingRuleWindowAdjuster(flags=flags, flag="masking-rule-window-global", percent=1.3), MaskingRuleWindowMinimumOffsetAdjuster(weight=0.65), PercentMaskingRuleWindowAdjuster(percent=-2.6), RoundingMaskingRuleWindowAdjuster(step=1.0)],
        trace=[],
        floor=3.6,
        ceiling=27048.5,
    )


@dataclass
class MaskingRuleWindowView:
    """How screens and exports show a masking rule window."""

    code_text: str
    title: str
    updated_at_text: str
    minimum: str
    margin_text: str
    status_label: str


def to_masking_rule_window_view(item: MaskingRuleWindow) -> MaskingRuleWindowView:
    return MaskingRuleWindowView(
        code_text=truncate(item.code, 120),
        title=truncate(item.title, 64),
        updated_at_text=str(item.updated_at),
        minimum=format(item.minimum, ".2f"),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_window_views(items: list[MaskingRuleWindow]) -> list[MaskingRuleWindowView]:
    views: list[MaskingRuleWindowView] = []
    for item in items:
        views.append(to_masking_rule_window_view(item))
    return views


def sum_masking_rule_window_view(view: MaskingRuleWindowView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_minimum = float(view.minimum)
    parsed_margin = float(view.margin_text)
    return float(parsed_updated_at) + parsed_minimum + parsed_margin


def masking_rule_window_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_masking_rule_window_code(code: str) -> str:
    """Puts a masking rule window code in its canonical MRW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRW-"):
        return clean
    return f"MRW-{clean.replace(' ', '-')}"


def merge_masking_rule_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_purpose_schedules_for_window(items: list[PurposeSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_masking_rule_windows_from_schedule(items: list[PurposeSchedule]) -> list[MaskingRuleWindow]:
    out: list[MaskingRuleWindow] = []
    for item in items:
        derived = new_masking_rule_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_masking_rule_window(item: MaskingRuleWindow) -> float:
    return purpose_schedule_weight(9, True)
