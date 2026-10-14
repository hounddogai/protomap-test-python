"""Lenient purpose windows: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LenientPurposeWindowStatus(StrEnum):
    """Where a lenient purpose window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientPurposeWindow:
    """A lenient purpose window. Its code is unique within a tenant."""

    code: str
    label: str
    partition: str
    attributes: dict[str, str]
    pinned: bool
    feature_name: str
    region: str
    external_ref: str
    score: float
    status: LenientPurposeWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientPurposeWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientPurposeWindowStatus) -> bool:
        match self.status:
            case LenientPurposeWindowStatus.PROPOSED:
                match next_:
                    case LenientPurposeWindowStatus.APPROVED:
                        return True
                return False
            case LenientPurposeWindowStatus.APPROVED:
                match next_:
                    case LenientPurposeWindowStatus.WITHDRAWN:
                        return True
                return False
            case LenientPurposeWindowStatus.REJECTED:
                match next_:
                    case LenientPurposeWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientPurposeWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient purpose window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> LenientPurposeWindow:
        return LenientPurposeWindow(
            code=self.code,
            label=self.label,
            partition=self.partition,
            attributes=self.attributes,
            pinned=self.pinned,
            feature_name=self.feature_name,
            region=self.region,
            external_ref=self.external_ref,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_purpose_window(code: str, label: str) -> LenientPurposeWindow:
    """Starts a lenient purpose window in status proposed."""
    return LenientPurposeWindow(
        code=code,
        label=label,
        partition="",
        attributes={},
        pinned=False,
        feature_name="",
        region="",
        external_ref="",
        score=0.0,
        status=LenientPurposeWindowStatus.PROPOSED,
    )


class LenientPurposeWindowStore(Protocol):
    """Keeps lenient purpose windows by code."""

    def find(self, code: str) -> LenientPurposeWindow | None: ...

    def save(self, item: LenientPurposeWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientPurposeWindow]: ...


@dataclass
class MemoryLenientPurposeWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientPurposeWindow]
    order: list[str]

    def find(self, code: str) -> LenientPurposeWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientPurposeWindow) -> None:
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

    def list(self) -> list[LenientPurposeWindow]:
        out: list[LenientPurposeWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_purpose_window_store() -> LenientPurposeWindowStore:
    return MemoryLenientPurposeWindowStore(items={}, order=[])


@dataclass
class CachedLenientPurposeWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientPurposeWindowStore
    entries: dict[str, LenientPurposeWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientPurposeWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientPurposeWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientPurposeWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientPurposeWindow]:
        return self.inner.list()


def new_cached_lenient_purpose_window_store(
    inner: MemoryLenientPurposeWindowStore,
    ttl: int,
    clock: Clock,
) -> LenientPurposeWindowStore:
    return CachedLenientPurposeWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientPurposeWindowQuery:
    """Selects lenient purpose windows. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientPurposeWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientPurposeWindow]) -> list[LenientPurposeWindow]:
        matched: list[LenientPurposeWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_purpose_windows(
    store: LenientPurposeWindowStore,
    query: LenientPurposeWindowQuery,
) -> list[LenientPurposeWindow]:
    return query.apply(store.list())


class LenientPurposeWindowAdjuster(Protocol):
    """One step of the lenient purpose window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientPurposeWindow, value: float) -> float: ...


@dataclass
class PercentLenientPurposeWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientPurposeWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientPurposeWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientPurposeWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientPurposeWindowScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: LenientPurposeWindow, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class MinimumLenientPurposeWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientPurposeWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientPurposeWindowEngine:
    """Runs the lenient purpose window steps in order and keeps a trace of each."""

    steps: list[LenientPurposeWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientPurposeWindow) -> float:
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

    def evaluate_all(self, items: list[LenientPurposeWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_purpose_window_engine() -> LenientPurposeWindowEngine:
    return LenientPurposeWindowEngine(
        steps=[PercentLenientPurposeWindowAdjuster(percent=-18.0), RoundingLenientPurposeWindowAdjuster(step=0.05), LenientPurposeWindowScoreOffsetAdjuster(weight=0.27), MinimumLenientPurposeWindowAdjuster(minimum=26.4)],
        trace=[],
        floor=2.7,
        ceiling=56351.9,
    )


@dataclass
class LenientPurposeWindowView:
    """How screens and exports show a lenient purpose window."""

    code_text: str
    label: str
    partition: str
    pinned: str
    feature_name_text: str
    region: str
    external_ref: str
    score_text: str
    status_label: str


def to_lenient_purpose_window_view(item: LenientPurposeWindow) -> LenientPurposeWindowView:
    return LenientPurposeWindowView(
        code_text=item.code,
        label=item.label,
        partition=truncate(item.partition, 80),
        pinned=f"{item.pinned}",
        feature_name_text=truncate(item.feature_name, 120),
        region=truncate(item.region, 120),
        external_ref=item.external_ref,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_purpose_window_views(items: list[LenientPurposeWindow]) -> list[LenientPurposeWindowView]:
    views: list[LenientPurposeWindowView] = []
    for item in items:
        views.append(to_lenient_purpose_window_view(item))
    return views


def sum_lenient_purpose_window_view(view: LenientPurposeWindowView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


def lenient_purpose_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_purpose_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_purpose_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49490.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49490.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_purpose_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
