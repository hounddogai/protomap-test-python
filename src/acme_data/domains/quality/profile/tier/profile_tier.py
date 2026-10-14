"""Profile tiers: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileTierStatus(StrEnum):
    """Where a profile tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ProfileTier:
    """One profile tier, with what the planners need to act on it."""

    code: str
    title: str
    external_ref: str
    quantity: int
    maximum: float
    pinned: bool
    attempts: int
    weight: float
    minimum: float
    row_count: int
    status: ProfileTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ProfileTierStatus) -> bool:
        match self.status:
            case ProfileTierStatus.IDLE:
                return next_ == ProfileTierStatus.WARMING
            case ProfileTierStatus.WARMING:
                return next_ == ProfileTierStatus.READY or next_ == ProfileTierStatus.DRAINING
            case ProfileTierStatus.READY:
                return next_ == ProfileTierStatus.DRAINING or next_ == ProfileTierStatus.STOPPED
            case ProfileTierStatus.DRAINING:
                match next_:
                    case ProfileTierStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'profile tier'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.quantity) + float(self.attempts), 2)

    def copy(self) -> ProfileTier:
        return ProfileTier(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            quantity=self.quantity,
            maximum=self.maximum,
            pinned=self.pinned,
            attempts=self.attempts,
            weight=self.weight,
            minimum=self.minimum,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_tier(code: str, title: str) -> ProfileTier:
    """Starts a profile tier in status idle."""
    return ProfileTier(
        code=code,
        title=title,
        external_ref="",
        quantity=0,
        maximum=0.0,
        pinned=False,
        attempts=0,
        weight=0.0,
        minimum=0.0,
        row_count=0,
        status=ProfileTierStatus.IDLE,
    )


class ProfileTierStore(Protocol):
    """Keeps profile tiers by code."""

    def find(self, code: str) -> ProfileTier | None: ...

    def save(self, item: ProfileTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileTier]: ...


@dataclass
class MemoryProfileTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileTier]
    order: list[str]

    def find(self, code: str) -> ProfileTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileTier) -> None:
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

    def list(self) -> list[ProfileTier]:
        out: list[ProfileTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_tier_store() -> ProfileTierStore:
    return MemoryProfileTierStore(items={}, order=[])


@dataclass
class CachedProfileTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileTierStore
    entries: dict[str, ProfileTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileTier]:
        return self.inner.list()


def new_cached_profile_tier_store(inner: MemoryProfileTierStore, ttl: int, clock: Clock) -> ProfileTierStore:
    return CachedProfileTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileTierQuery:
    """Selects profile tiers. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileTier]) -> list[ProfileTier]:
        matched: list[ProfileTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_tiers(store: ProfileTierStore, query: ProfileTierQuery) -> list[ProfileTier]:
    return query.apply(store.list())


class ProfileTierFactor(Protocol):
    """One step of the profile tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileTier, value: float) -> float: ...


@dataclass
class ProfileTierQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: ProfileTier, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class MinimumProfileTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapProfileTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ProfileTierEngine:
    """Runs the profile tier steps in order and keeps a trace of each."""

    steps: list[ProfileTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ProfileTier) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_profile_tier_engine() -> ProfileTierEngine:
    return ProfileTierEngine(
        steps=[ProfileTierQuantityOffsetAdjuster(weight=0.82), MinimumProfileTierAdjuster(minimum=26.1), CapProfileTierAdjuster(cap=14892.0)],
        trace=[],
        floor=3.4,
        ceiling=63135.5,
    )


@dataclass
class ProfileTierView:
    """How screens and exports show a profile tier."""

    code: str
    title_text: str
    external_ref_text: str
    quantity_text: str
    maximum: str
    pinned: str
    attempts: str
    weight: str
    minimum_text: str
    row_count: str
    status_label: str


def to_profile_tier_view(item: ProfileTier) -> ProfileTierView:
    return ProfileTierView(
        code=truncate(item.code, 80),
        title_text=item.title,
        external_ref_text=item.external_ref,
        quantity_text=str(item.quantity),
        maximum=format(item.maximum, ".2f"),
        pinned=f"{item.pinned}",
        attempts=str(item.attempts),
        weight=format(item.weight, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_profile_tier_views(items: list[ProfileTier]) -> list[ProfileTierView]:
    views: list[ProfileTierView] = []
    for item in items:
        views.append(to_profile_tier_view(item))
    return views


def sum_profile_tier_view(view: ProfileTierView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_maximum = float(view.maximum)
    parsed_attempts = int(view.attempts)
    return float(parsed_quantity) + parsed_maximum + float(parsed_attempts)


@dataclass
class ProfileTierReport:
    """Totals of profile tiers by title."""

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


def build_profile_tier_report(title: str, items: list[ProfileTier], clock: Clock) -> ProfileTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ProfileTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def profile_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6727.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6727.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_profile_tier_code(code: str) -> str:
    """Puts a profile tier code in its canonical PT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PT-"):
        return clean
    return f"PT-{clean.replace(' ', '-')}"


def probe_profile_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
