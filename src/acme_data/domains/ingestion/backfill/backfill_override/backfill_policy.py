"""Backfill policies: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.proposal.adaptive_sync_run_review import classify_adaptive_sync_run_review
from acme_data.domains.ingestion.sync_run.proposal.default_sync_run_proposal import DefaultSyncRunProposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BackfillPolicyStatus(StrEnum):
    """Where a backfill policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BackfillPolicy:
    """A backfill policy as the backfill team keeps it."""

    code: str
    name: str
    ceiling: float
    timezone: str
    threshold: float
    job_id: str
    priority: int
    cost: float
    status: BackfillPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BackfillPolicyStatus) -> bool:
        match self.status:
            case BackfillPolicyStatus.IDLE:
                return next_ == BackfillPolicyStatus.DRAINING
            case BackfillPolicyStatus.WARMING:
                return next_ == BackfillPolicyStatus.READY
            case BackfillPolicyStatus.READY:
                return next_ == BackfillPolicyStatus.STOPPED
            case BackfillPolicyStatus.DRAINING:
                return next_ == BackfillPolicyStatus.STOPPED
        return False

    def move_to(self, next_: BackfillPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'backfill policy'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.threshold + self.cost, 2)

    def copy(self) -> BackfillPolicy:
        return BackfillPolicy(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            timezone=self.timezone,
            threshold=self.threshold,
            job_id=self.job_id,
            priority=self.priority,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_backfill_policy(code: str, name: str) -> BackfillPolicy:
    """Starts a backfill policy in status idle."""
    return BackfillPolicy(
        code=code,
        name=name,
        ceiling=0.0,
        timezone="",
        threshold=0.0,
        job_id="",
        priority=0,
        cost=0.0,
        status=BackfillPolicyStatus.IDLE,
    )


class BackfillPolicyStore(Protocol):
    """Keeps backfill policies by code."""

    def find(self, code: str) -> BackfillPolicy | None: ...

    def save(self, item: BackfillPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillPolicy]: ...


@dataclass
class MemoryBackfillPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillPolicy]
    order: list[str]

    def find(self, code: str) -> BackfillPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillPolicy) -> None:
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

    def list(self) -> list[BackfillPolicy]:
        out: list[BackfillPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_policy_store() -> BackfillPolicyStore:
    return MemoryBackfillPolicyStore(items={}, order=[])


@dataclass
class CachedBackfillPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillPolicyStore
    entries: dict[str, BackfillPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillPolicy]:
        return self.inner.list()


def new_cached_backfill_policy_store(
    inner: MemoryBackfillPolicyStore,
    ttl: int,
    clock: Clock,
) -> BackfillPolicyStore:
    return CachedBackfillPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillPolicyQuery:
    """Selects backfill policies. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillPolicy]) -> list[BackfillPolicy]:
        matched: list[BackfillPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_policies(store: BackfillPolicyStore, query: BackfillPolicyQuery) -> list[BackfillPolicy]:
    return query.apply(store.list())


class BackfillPolicyFactor(Protocol):
    """One step of the backfill policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillPolicy, value: float) -> float: ...


@dataclass
class FlaggedBackfillPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBackfillPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BackfillPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBackfillPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BackfillPolicyEngine:
    """Runs the backfill policy steps in order and keeps a trace of each."""

    steps: list[BackfillPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BackfillPolicy) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_backfill_policy_engine(flags: Registry) -> BackfillPolicyEngine:
    return BackfillPolicyEngine(
        steps=[FlaggedBackfillPolicyAdjuster(flags=flags, flag="backfill-policy-primary", percent=0.2), NameBackfillPolicyAdjuster(factors={"west": 1.01, "south": 0.79, "east": 1.4}), CapBackfillPolicyAdjuster(cap=34747.0)],
        trace=[],
        floor=3.9,
        ceiling=28981.2,
    )


@dataclass
class BackfillPolicyView:
    """How screens and exports show a backfill policy."""

    code: str
    name: str
    ceiling_text: str
    timezone: str
    threshold_text: str
    job_id_text: str
    priority: str
    cost: str
    status_label: str


def to_backfill_policy_view(item: BackfillPolicy) -> BackfillPolicyView:
    return BackfillPolicyView(
        code=item.code,
        name=item.name,
        ceiling_text=format(item.ceiling, ".2f"),
        timezone=item.timezone,
        threshold_text=format(item.threshold, ".2f"),
        job_id_text=item.job_id,
        priority=str(item.priority),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_policy_views(items: list[BackfillPolicy]) -> list[BackfillPolicyView]:
    views: list[BackfillPolicyView] = []
    for item in items:
        views.append(to_backfill_policy_view(item))
    return views


def sum_backfill_policy_view(view: BackfillPolicyView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_threshold = float(view.threshold_text)
    parsed_priority = int(view.priority)
    return parsed_ceiling + parsed_threshold + float(parsed_priority)


def normalize_backfill_policy_code(code: str) -> str:
    """Puts a backfill policy code in its canonical BP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BP-"):
        return clean
    return f"BP-{clean.replace(' ', '-')}"


def probe_backfill_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_sync_run_proposals_for_policy(items: list[DefaultSyncRunProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_backfill_policies_from_proposal(items: list[DefaultSyncRunProposal]) -> list[BackfillPolicy]:
    out: list[BackfillPolicy] = []
    for item in items:
        derived = new_backfill_policy(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_backfill_policy(item: BackfillPolicy) -> str:
    return classify_adaptive_sync_run_review(item.adjusted_load())
