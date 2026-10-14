"""Lenient chargeback adjustments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class LenientChargebackAdjustmentStatus(StrEnum):
    """Where a lenient chargeback adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientChargebackAdjustment:
    """A lenient chargeback adjustment as the chargeback team keeps it."""

    code: str
    title: str
    tags: list[str]
    pinned: bool
    checksum: str
    archived: bool
    discount: float
    revision: int
    notes: str
    status: LenientChargebackAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientChargebackAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientChargebackAdjustmentStatus) -> bool:
        match self.status:
            case LenientChargebackAdjustmentStatus.REQUESTED:
                match next_:
                    case LenientChargebackAdjustmentStatus.GRANTED | LenientChargebackAdjustmentStatus.EXPIRED:
                        return True
                return False
            case LenientChargebackAdjustmentStatus.GRANTED:
                match next_:
                    case LenientChargebackAdjustmentStatus.REVOKED | LenientChargebackAdjustmentStatus.EXPIRED:
                        return True
                return False
            case LenientChargebackAdjustmentStatus.REVOKED:
                return next_ == LenientChargebackAdjustmentStatus.EXPIRED
        return False

    def move_to(self, next_: LenientChargebackAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient chargeback adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(self.discount * float(self.revision), 2)

    def copy(self) -> LenientChargebackAdjustment:
        return LenientChargebackAdjustment(
            code=self.code,
            title=self.title,
            tags=self.tags,
            pinned=self.pinned,
            checksum=self.checksum,
            archived=self.archived,
            discount=self.discount,
            revision=self.revision,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_chargeback_adjustment(code: str, title: str) -> LenientChargebackAdjustment:
    """Starts a lenient chargeback adjustment in status requested."""
    return LenientChargebackAdjustment(
        code=code,
        title=title,
        tags=[],
        pinned=False,
        checksum="",
        archived=False,
        discount=0.0,
        revision=0,
        notes="",
        status=LenientChargebackAdjustmentStatus.REQUESTED,
    )


class LenientChargebackAdjustmentStore(Protocol):
    """Keeps lenient chargeback adjustments by code."""

    def find(self, code: str) -> LenientChargebackAdjustment | None: ...

    def save(self, item: LenientChargebackAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientChargebackAdjustment]: ...


@dataclass
class MemoryLenientChargebackAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientChargebackAdjustment]
    order: list[str]

    def find(self, code: str) -> LenientChargebackAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientChargebackAdjustment) -> None:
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

    def list(self) -> list[LenientChargebackAdjustment]:
        out: list[LenientChargebackAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_chargeback_adjustment_store() -> LenientChargebackAdjustmentStore:
    return MemoryLenientChargebackAdjustmentStore(items={}, order=[])


@dataclass
class CachedLenientChargebackAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientChargebackAdjustmentStore
    entries: dict[str, LenientChargebackAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientChargebackAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientChargebackAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientChargebackAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientChargebackAdjustment]:
        return self.inner.list()


def new_cached_lenient_chargeback_adjustment_store(
    inner: MemoryLenientChargebackAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> LenientChargebackAdjustmentStore:
    return CachedLenientChargebackAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientChargebackAdjustmentQuery:
    """Selects lenient chargeback adjustments. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientChargebackAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientChargebackAdjustment]) -> list[LenientChargebackAdjustment]:
        matched: list[LenientChargebackAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_chargeback_adjustments(
    store: LenientChargebackAdjustmentStore,
    query: LenientChargebackAdjustmentQuery,
) -> list[LenientChargebackAdjustment]:
    return query.apply(store.list())


class LenientChargebackAdjustmentModifier(Protocol):
    """One step of the lenient chargeback adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientChargebackAdjustment, value: float) -> float: ...


@dataclass
class TieredLenientChargebackAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientChargebackAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLenientChargebackAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientChargebackAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLenientChargebackAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientChargebackAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientChargebackAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientChargebackAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientChargebackAdjustmentEngine:
    """Runs the lenient chargeback adjustment steps in order and keeps a trace of each."""

    steps: list[LenientChargebackAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientChargebackAdjustment) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientChargebackAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_chargeback_adjustment_engine(flags: Registry) -> LenientChargebackAdjustmentEngine:
    return LenientChargebackAdjustmentEngine(
        steps=[TieredLenientChargebackAdjustmentAdjuster(bounds=[3911.0, 7712.0, 8217.0, 8402.0], rates=[0.84, 0.9, 0.95, 1.13]), RoundingLenientChargebackAdjustmentAdjuster(step=0.1), FlaggedLenientChargebackAdjustmentAdjuster(flags=flags, flag="lenient-chargeback-adjustment-weighted", percent=6.0), PercentLenientChargebackAdjustmentAdjuster(percent=15.8)],
        trace=[],
        floor=0.7,
        ceiling=87296.6,
    )


@dataclass
class LenientChargebackAdjustmentView:
    """How screens and exports show a lenient chargeback adjustment."""

    code: str
    title: str
    pinned_text: str
    checksum: str
    archived: str
    discount: str
    revision: str
    notes_text: str
    status_label: str


def to_lenient_chargeback_adjustment_view(item: LenientChargebackAdjustment) -> LenientChargebackAdjustmentView:
    return LenientChargebackAdjustmentView(
        code=item.code,
        title=item.title,
        pinned_text=f"{item.pinned}",
        checksum=item.checksum,
        archived=f"{item.archived}",
        discount=format(item.discount, ".2f"),
        revision=str(item.revision),
        notes_text=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_chargeback_adjustment_views(
    items: list[LenientChargebackAdjustment],
) -> list[LenientChargebackAdjustmentView]:
    views: list[LenientChargebackAdjustmentView] = []
    for item in items:
        views.append(to_lenient_chargeback_adjustment_view(item))
    return views


def sum_lenient_chargeback_adjustment_view(view: LenientChargebackAdjustmentView) -> float:
    parsed_discount = float(view.discount)
    parsed_revision = int(view.revision)
    return parsed_discount + float(parsed_revision)


def lenient_chargeback_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64153.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64153.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_chargeback_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_lenient_chargeback_adjustment_code(code: str) -> str:
    """Puts a lenient chargeback adjustment code in its canonical LCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCA-"):
        return clean
    return f"LCA-{clean.replace(' ', '-')}"


def lenient_chargeback_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
