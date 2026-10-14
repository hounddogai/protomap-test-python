"""Manual glossary term slots: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.default_policy_window.primary_tag_policy_milestone import (
    PrimaryTagPolicyMilestone,
    primary_tag_policy_milestone_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualGlossaryTermSlotStatus(StrEnum):
    """Where a manual glossary term slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualGlossaryTermSlot:
    """A manual glossary term slot. Its code is unique within a tenant."""

    code: str
    title: str
    approved: bool
    phone: str
    attempts: int
    visible: bool
    partition: str
    window_days: int
    status: ManualGlossaryTermSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualGlossaryTermSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualGlossaryTermSlotStatus) -> bool:
        match self.status:
            case ManualGlossaryTermSlotStatus.REQUESTED:
                match next_:
                    case ManualGlossaryTermSlotStatus.GRANTED | ManualGlossaryTermSlotStatus.EXPIRED:
                        return True
                return False
            case ManualGlossaryTermSlotStatus.GRANTED:
                return next_ == ManualGlossaryTermSlotStatus.REVOKED or next_ == ManualGlossaryTermSlotStatus.EXPIRED
            case ManualGlossaryTermSlotStatus.REVOKED:
                match next_:
                    case ManualGlossaryTermSlotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualGlossaryTermSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual glossary term slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.attempts) * float(self.window_days), 2)

    def copy(self) -> ManualGlossaryTermSlot:
        return ManualGlossaryTermSlot(
            code=self.code,
            title=self.title,
            approved=self.approved,
            phone=self.phone,
            attempts=self.attempts,
            visible=self.visible,
            partition=self.partition,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_glossary_term_slot(code: str, title: str) -> ManualGlossaryTermSlot:
    """Starts a manual glossary term slot in status requested."""
    return ManualGlossaryTermSlot(
        code=code,
        title=title,
        approved=False,
        phone="",
        attempts=0,
        visible=False,
        partition="",
        window_days=0,
        status=ManualGlossaryTermSlotStatus.REQUESTED,
    )


class ManualGlossaryTermSlotStore(Protocol):
    """Keeps manual glossary term slots by code."""

    def find(self, code: str) -> ManualGlossaryTermSlot | None: ...

    def save(self, item: ManualGlossaryTermSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualGlossaryTermSlot]: ...


@dataclass
class MemoryManualGlossaryTermSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualGlossaryTermSlot]
    order: list[str]

    def find(self, code: str) -> ManualGlossaryTermSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualGlossaryTermSlot) -> None:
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

    def list(self) -> list[ManualGlossaryTermSlot]:
        out: list[ManualGlossaryTermSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_glossary_term_slot_store() -> ManualGlossaryTermSlotStore:
    return MemoryManualGlossaryTermSlotStore(items={}, order=[])


@dataclass
class CachedManualGlossaryTermSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualGlossaryTermSlotStore
    entries: dict[str, ManualGlossaryTermSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualGlossaryTermSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualGlossaryTermSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualGlossaryTermSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualGlossaryTermSlot]:
        return self.inner.list()


def new_cached_manual_glossary_term_slot_store(
    inner: MemoryManualGlossaryTermSlotStore,
    ttl: int,
    clock: Clock,
) -> ManualGlossaryTermSlotStore:
    return CachedManualGlossaryTermSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualGlossaryTermSlotQuery:
    """Selects manual glossary term slots. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualGlossaryTermSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualGlossaryTermSlot]) -> list[ManualGlossaryTermSlot]:
        matched: list[ManualGlossaryTermSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_glossary_term_slots(
    store: ManualGlossaryTermSlotStore,
    query: ManualGlossaryTermSlotQuery,
) -> list[ManualGlossaryTermSlot]:
    return query.apply(store.list())


class ManualGlossaryTermSlotFactor(Protocol):
    """One step of the manual glossary term slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualGlossaryTermSlot, value: float) -> float: ...


@dataclass
class PercentManualGlossaryTermSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualGlossaryTermSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualGlossaryTermSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualGlossaryTermSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualGlossaryTermSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualGlossaryTermSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleManualGlossaryTermSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualGlossaryTermSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapManualGlossaryTermSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualGlossaryTermSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualGlossaryTermSlotAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ManualGlossaryTermSlot, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class ManualGlossaryTermSlotEngine:
    """Runs the manual glossary term slot steps in order and keeps a trace of each."""

    steps: list[ManualGlossaryTermSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualGlossaryTermSlot) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualGlossaryTermSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_glossary_term_slot_engine(flags: Registry) -> ManualGlossaryTermSlotEngine:
    return ManualGlossaryTermSlotEngine(
        steps=[PercentManualGlossaryTermSlotAdjuster(percent=9.8), MinimumManualGlossaryTermSlotAdjuster(minimum=19.3), FlaggedManualGlossaryTermSlotAdjuster(flags=flags, flag="manual-glossary-term-slot-rolling", percent=-6.3), TitleManualGlossaryTermSlotAdjuster(factors={"north": 0.97, "online": 0.76}), CapManualGlossaryTermSlotAdjuster(cap=3080.0), ManualGlossaryTermSlotAttemptsOffsetAdjuster(weight=1.63)],
        trace=[],
        floor=3.8,
        ceiling=35285.5,
    )


@dataclass
class ManualGlossaryTermSlotView:
    """How screens and exports show a manual glossary term slot."""

    code: str
    title_text: str
    approved: str
    phone: str
    attempts: str
    visible: str
    partition_text: str
    window_days: str
    status_label: str


def to_manual_glossary_term_slot_view(item: ManualGlossaryTermSlot) -> ManualGlossaryTermSlotView:
    return ManualGlossaryTermSlotView(
        code=item.code,
        title_text=item.title,
        approved=f"{item.approved}",
        phone=truncate(item.phone, 120),
        attempts=str(item.attempts),
        visible=f"{item.visible}",
        partition_text=item.partition,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_manual_glossary_term_slot_views(items: list[ManualGlossaryTermSlot]) -> list[ManualGlossaryTermSlotView]:
    views: list[ManualGlossaryTermSlotView] = []
    for item in items:
        views.append(to_manual_glossary_term_slot_view(item))
    return views


def sum_manual_glossary_term_slot_view(view: ManualGlossaryTermSlotView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_window_days = int(view.window_days)
    return float(parsed_attempts) + float(parsed_window_days)


@dataclass
class ManualGlossaryTermSlotReport:
    """Totals of manual glossary term slots by title."""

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


def build_manual_glossary_term_slot_report(
    title: str,
    items: list[ManualGlossaryTermSlot],
    clock: Clock,
) -> ManualGlossaryTermSlotReport:
    groups: dict[str, list[ManualGlossaryTermSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualGlossaryTermSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ManualGlossaryTermSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_manual_glossary_term_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-glossary-term-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_glossary_term_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_tag_policy_milestones_for_slot(items: list[PrimaryTagPolicyMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_manual_glossary_term_slots_from_milestone(
    items: list[PrimaryTagPolicyMilestone],
) -> list[ManualGlossaryTermSlot]:
    out: list[ManualGlossaryTermSlot] = []
    for item in items:
        derived = new_manual_glossary_term_slot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_manual_glossary_term_slot(item: ManualGlossaryTermSlot) -> float:
    return primary_tag_policy_milestone_weight(4, True)
