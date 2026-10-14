"""Parameter slots: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.rule.schedule_baseline import normalize_schedule_baseline_code
from acme_data.domains.notebooks.schedule.rule.schedule_rule import ScheduleRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ParameterSlotStatus(StrEnum):
    """Where a parameter slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterSlot:
    """One parameter slot, with what the planners need to act on it."""

    code: str
    label: str
    archived: bool
    channel: str
    priority: int
    watermark: int
    approved: bool
    feature_name: str
    quantity: int
    reviewer: str
    job_id: str
    status: ParameterSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterSlotStatus) -> bool:
        match self.status:
            case ParameterSlotStatus.REQUESTED:
                match next_:
                    case ParameterSlotStatus.REVOKED | ParameterSlotStatus.EXPIRED:
                        return True
                return False
            case ParameterSlotStatus.GRANTED:
                return next_ == ParameterSlotStatus.REVOKED
            case ParameterSlotStatus.REVOKED:
                match next_:
                    case ParameterSlotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(float(self.quantity) * float(self.priority), 2)

    def copy(self) -> ParameterSlot:
        return ParameterSlot(
            code=self.code,
            label=self.label,
            archived=self.archived,
            channel=self.channel,
            priority=self.priority,
            watermark=self.watermark,
            approved=self.approved,
            feature_name=self.feature_name,
            quantity=self.quantity,
            reviewer=self.reviewer,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_parameter_slot(code: str, label: str) -> ParameterSlot:
    """Starts a parameter slot in status requested."""
    return ParameterSlot(
        code=code,
        label=label,
        archived=False,
        channel="",
        priority=0,
        watermark=0,
        approved=False,
        feature_name="",
        quantity=0,
        reviewer="",
        job_id="",
        status=ParameterSlotStatus.REQUESTED,
    )


class ParameterSlotStore(Protocol):
    """Keeps parameter slots by code."""

    def find(self, code: str) -> ParameterSlot | None: ...

    def save(self, item: ParameterSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterSlot]: ...


@dataclass
class MemoryParameterSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterSlot]
    order: list[str]

    def find(self, code: str) -> ParameterSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterSlot) -> None:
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

    def list(self) -> list[ParameterSlot]:
        out: list[ParameterSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_slot_store() -> ParameterSlotStore:
    return MemoryParameterSlotStore(items={}, order=[])


@dataclass
class CachedParameterSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterSlotStore
    entries: dict[str, ParameterSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterSlot]:
        return self.inner.list()


def new_cached_parameter_slot_store(inner: MemoryParameterSlotStore, ttl: int, clock: Clock) -> ParameterSlotStore:
    return CachedParameterSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterSlotQuery:
    """Selects parameter slots. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterSlot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterSlot]) -> list[ParameterSlot]:
        matched: list[ParameterSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_slots(store: ParameterSlotStore, query: ParameterSlotQuery) -> list[ParameterSlot]:
    return query.apply(store.list())


@dataclass
class ParameterSlotView:
    """How screens and exports show a parameter slot."""

    code_text: str
    label: str
    archived_text: str
    channel_text: str
    priority_text: str
    watermark: str
    approved: str
    feature_name: str
    quantity: str
    reviewer: str
    job_id: str
    status_label: str


def to_parameter_slot_view(item: ParameterSlot) -> ParameterSlotView:
    return ParameterSlotView(
        code_text=item.code,
        label=item.label,
        archived_text=f"{item.archived}",
        channel_text=item.channel,
        priority_text=str(item.priority),
        watermark=str(item.watermark),
        approved=f"{item.approved}",
        feature_name=item.feature_name,
        quantity=str(item.quantity),
        reviewer=item.reviewer,
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_parameter_slot_views(items: list[ParameterSlot]) -> list[ParameterSlotView]:
    views: list[ParameterSlotView] = []
    for item in items:
        views.append(to_parameter_slot_view(item))
    return views


def sum_parameter_slot_view(view: ParameterSlotView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_watermark = int(view.watermark)
    parsed_quantity = int(view.quantity)
    return float(parsed_priority) + float(parsed_watermark) + float(parsed_quantity)


def normalize_parameter_slot_code(code: str) -> str:
    """Puts a parameter slot code in its canonical PS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PS-"):
        return clean
    return f"PS-{clean.replace(' ', '-')}"


def probe_parameter_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def parameter_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_parameter_slot(score: float) -> str:
    """Names the band a parameter slot score falls in."""
    if score < 70.7:
        return "watch"
    if score < 85.1:
        return "ok"
    return "elevated"


def summarize_schedule_rules_for_slot(items: list[ScheduleRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_parameter_slots_from_rule(items: list[ScheduleRule]) -> list[ParameterSlot]:
    out: list[ParameterSlot] = []
    for item in items:
        derived = new_parameter_slot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_parameter_slot(item: ParameterSlot) -> str:
    return normalize_schedule_baseline_code(item.code)
