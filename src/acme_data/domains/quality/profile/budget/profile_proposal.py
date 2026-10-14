"""Profile proposals: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileProposalStatus(StrEnum):
    """Where a profile proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileProposal:
    """A profile proposal as the profile team keeps it."""

    code: str
    title: str
    revision: int
    priority: int
    weight: float
    status: ProfileProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileProposalStatus) -> bool:
        match self.status:
            case ProfileProposalStatus.NEW:
                return next_ == ProfileProposalStatus.QUEUED or next_ == ProfileProposalStatus.FAILED
            case ProfileProposalStatus.QUEUED:
                match next_:
                    case ProfileProposalStatus.RUNNING | ProfileProposalStatus.FAILED:
                        return True
                return False
            case ProfileProposalStatus.RUNNING:
                match next_:
                    case ProfileProposalStatus.DONE:
                        return True
                return False
            case ProfileProposalStatus.DONE:
                match next_:
                    case ProfileProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'profile proposal'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.weight * float(self.revision), 2)

    def copy(self) -> ProfileProposal:
        return ProfileProposal(
            code=self.code,
            title=self.title,
            revision=self.revision,
            priority=self.priority,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_proposal(code: str, title: str) -> ProfileProposal:
    """Starts a profile proposal in status new."""
    return ProfileProposal(
        code=code,
        title=title,
        revision=0,
        priority=0,
        weight=0.0,
        status=ProfileProposalStatus.NEW,
    )


class ProfileProposalStore(Protocol):
    """Keeps profile proposals by code."""

    def find(self, code: str) -> ProfileProposal | None: ...

    def save(self, item: ProfileProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileProposal]: ...


@dataclass
class MemoryProfileProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileProposal]
    order: list[str]

    def find(self, code: str) -> ProfileProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileProposal) -> None:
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

    def list(self) -> list[ProfileProposal]:
        out: list[ProfileProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_proposal_store() -> ProfileProposalStore:
    return MemoryProfileProposalStore(items={}, order=[])


@dataclass
class CachedProfileProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileProposalStore
    entries: dict[str, ProfileProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileProposal]:
        return self.inner.list()


def new_cached_profile_proposal_store(
    inner: MemoryProfileProposalStore,
    ttl: int,
    clock: Clock,
) -> ProfileProposalStore:
    return CachedProfileProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileProposalQuery:
    """Selects profile proposals. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileProposal]) -> list[ProfileProposal]:
        matched: list[ProfileProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_proposals(store: ProfileProposalStore, query: ProfileProposalQuery) -> list[ProfileProposal]:
    return query.apply(store.list())


class ProfileProposalAdjuster(Protocol):
    """One step of the profile proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileProposal, value: float) -> float: ...


@dataclass
class TieredProfileProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapProfileProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumProfileProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingProfileProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleProfileProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ProfileProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentProfileProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfileProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ProfileProposalEngine:
    """Runs the profile proposal steps in order and keeps a trace of each."""

    steps: list[ProfileProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ProfileProposal) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_profile_proposal_engine() -> ProfileProposalEngine:
    return ProfileProposalEngine(
        steps=[TieredProfileProposalAdjuster(bounds=[3216.0, 3891.0], rates=[0.97, 1.15]), CapProfileProposalAdjuster(cap=14913.0), MinimumProfileProposalAdjuster(minimum=36.2), RoundingProfileProposalAdjuster(step=0.05), TitleProfileProposalAdjuster(factors={"north": 0.77}), PercentProfileProposalAdjuster(percent=4.0)],
        trace=[],
        floor=2.6,
        ceiling=60126.4,
    )


@dataclass
class ProfileProposalReport:
    """Totals of profile proposals by title."""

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


def build_profile_proposal_report(title: str, items: list[ProfileProposal], clock: Clock) -> ProfileProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ProfileProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def profile_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_profile_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_profile_proposal(score: float) -> str:
    """Names the band a profile proposal score falls in."""
    if score < 20.5:
        return "medium"
    if score < 30.1:
        return "critical"
    if score < 31.5:
        return "watch"
    if score < 90.8:
        return "minimal"
    return "low"


def normalize_profile_proposal_code(code: str) -> str:
    """Puts a profile proposal code in its canonical PP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PP-"):
        return clean
    return f"PP-{clean.replace(' ', '-')}"
