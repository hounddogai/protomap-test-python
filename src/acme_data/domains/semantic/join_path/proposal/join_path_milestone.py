"""Join path milestones: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class JoinPathMilestoneStatus(StrEnum):
    """Where a join path milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class JoinPathMilestone:
    """The record of a join path milestone and its current status."""

    code: str
    title: str
    name: str
    attempts: int
    pinned: bool
    status: JoinPathMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: JoinPathMilestoneStatus) -> bool:
        match self.status:
            case JoinPathMilestoneStatus.REQUESTED:
                return next_ == JoinPathMilestoneStatus.GRANTED
            case JoinPathMilestoneStatus.GRANTED:
                return next_ == JoinPathMilestoneStatus.REVOKED or next_ == JoinPathMilestoneStatus.EXPIRED
            case JoinPathMilestoneStatus.REVOKED:
                match next_:
                    case JoinPathMilestoneStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'join path milestone'} {self.code}"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> JoinPathMilestone:
        return JoinPathMilestone(
            code=self.code,
            title=self.title,
            name=self.name,
            attempts=self.attempts,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_join_path_milestone(code: str, title: str) -> JoinPathMilestone:
    """Starts a join path milestone in status requested."""
    return JoinPathMilestone(
        code=code,
        title=title,
        name="",
        attempts=0,
        pinned=False,
        status=JoinPathMilestoneStatus.REQUESTED,
    )


class JoinPathMilestoneStore(Protocol):
    """Keeps join path milestones by code."""

    def find(self, code: str) -> JoinPathMilestone | None: ...

    def save(self, item: JoinPathMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathMilestone]: ...


@dataclass
class MemoryJoinPathMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathMilestone]
    order: list[str]

    def find(self, code: str) -> JoinPathMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathMilestone) -> None:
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

    def list(self) -> list[JoinPathMilestone]:
        out: list[JoinPathMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_milestone_store() -> JoinPathMilestoneStore:
    return MemoryJoinPathMilestoneStore(items={}, order=[])


@dataclass
class CachedJoinPathMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathMilestoneStore
    entries: dict[str, JoinPathMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathMilestone]:
        return self.inner.list()


def new_cached_join_path_milestone_store(
    inner: MemoryJoinPathMilestoneStore,
    ttl: int,
    clock: Clock,
) -> JoinPathMilestoneStore:
    return CachedJoinPathMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathMilestoneQuery:
    """Selects join path milestones. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathMilestone]) -> list[JoinPathMilestone]:
        matched: list[JoinPathMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_milestones(
    store: JoinPathMilestoneStore,
    query: JoinPathMilestoneQuery,
) -> list[JoinPathMilestone]:
    return query.apply(store.list())


class JoinPathMilestoneFactor(Protocol):
    """One step of the join path milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathMilestone, value: float) -> float: ...


@dataclass
class MinimumJoinPathMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleJoinPathMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: JoinPathMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapJoinPathMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class JoinPathMilestoneEngine:
    """Runs the join path milestone steps in order and keeps a trace of each."""

    steps: list[JoinPathMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: JoinPathMilestone) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_join_path_milestone_engine() -> JoinPathMilestoneEngine:
    return JoinPathMilestoneEngine(
        steps=[MinimumJoinPathMilestoneAdjuster(minimum=35.4), TitleJoinPathMilestoneAdjuster(factors={"central": 1.37}), CapJoinPathMilestoneAdjuster(cap=32508.0)],
        trace=[],
        floor=4.5,
        ceiling=7326.9,
    )


@dataclass
class JoinPathMilestoneView:
    """How screens and exports show a join path milestone."""

    code: str
    title_text: str
    name: str
    attempts_text: str
    pinned_text: str
    status_label: str


def to_join_path_milestone_view(item: JoinPathMilestone) -> JoinPathMilestoneView:
    return JoinPathMilestoneView(
        code=truncate(item.code, 80),
        title_text=item.title,
        name=item.name,
        attempts_text=str(item.attempts),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_join_path_milestone_views(items: list[JoinPathMilestone]) -> list[JoinPathMilestoneView]:
    views: list[JoinPathMilestoneView] = []
    for item in items:
        views.append(to_join_path_milestone_view(item))
    return views


def sum_join_path_milestone_view(view: JoinPathMilestoneView) -> float:
    parsed_attempts = int(view.attempts_text)
    return float(parsed_attempts)


def probe_join_path_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def join_path_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
