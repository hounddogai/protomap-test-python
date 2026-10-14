"""Pending guardrail manifests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingGuardrailManifestStatus(StrEnum):
    """Where a pending guardrail manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingGuardrailManifest:
    """A pending guardrail manifest. Its code is unique within a tenant."""

    code: str
    label: str
    phone: str
    weight: float
    null_ratio: float
    owner_team: str
    pinned: bool
    cost: float
    score: float
    discount: float
    grace_days: int
    status: PendingGuardrailManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingGuardrailManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingGuardrailManifestStatus) -> bool:
        match self.status:
            case PendingGuardrailManifestStatus.PLANNED:
                match next_:
                    case PendingGuardrailManifestStatus.SCHEDULED | PendingGuardrailManifestStatus.CANCELLED:
                        return True
                return False
            case PendingGuardrailManifestStatus.SCHEDULED:
                match next_:
                    case PendingGuardrailManifestStatus.COMPLETED | PendingGuardrailManifestStatus.CANCELLED:
                        return True
                return False
            case PendingGuardrailManifestStatus.IN_PROGRESS:
                return next_ == PendingGuardrailManifestStatus.COMPLETED
            case PendingGuardrailManifestStatus.COMPLETED:
                return next_ == PendingGuardrailManifestStatus.CANCELLED
        return False

    def move_to(self, next_: PendingGuardrailManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending guardrail manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(self.weight - self.discount, 2)

    def copy(self) -> PendingGuardrailManifest:
        return PendingGuardrailManifest(
            code=self.code,
            label=self.label,
            phone=self.phone,
            weight=self.weight,
            null_ratio=self.null_ratio,
            owner_team=self.owner_team,
            pinned=self.pinned,
            cost=self.cost,
            score=self.score,
            discount=self.discount,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_guardrail_manifest(code: str, label: str) -> PendingGuardrailManifest:
    """Starts a pending guardrail manifest in status planned."""
    return PendingGuardrailManifest(
        code=code,
        label=label,
        phone="",
        weight=0.0,
        null_ratio=0.0,
        owner_team="",
        pinned=False,
        cost=0.0,
        score=0.0,
        discount=0.0,
        grace_days=0,
        status=PendingGuardrailManifestStatus.PLANNED,
    )


class PendingGuardrailManifestStore(Protocol):
    """Keeps pending guardrail manifests by code."""

    def find(self, code: str) -> PendingGuardrailManifest | None: ...

    def save(self, item: PendingGuardrailManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingGuardrailManifest]: ...


@dataclass
class MemoryPendingGuardrailManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingGuardrailManifest]
    order: list[str]

    def find(self, code: str) -> PendingGuardrailManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingGuardrailManifest) -> None:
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

    def list(self) -> list[PendingGuardrailManifest]:
        out: list[PendingGuardrailManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_guardrail_manifest_store() -> PendingGuardrailManifestStore:
    return MemoryPendingGuardrailManifestStore(items={}, order=[])


@dataclass
class CachedPendingGuardrailManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingGuardrailManifestStore
    entries: dict[str, PendingGuardrailManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingGuardrailManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingGuardrailManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingGuardrailManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingGuardrailManifest]:
        return self.inner.list()


def new_cached_pending_guardrail_manifest_store(
    inner: MemoryPendingGuardrailManifestStore,
    ttl: int,
    clock: Clock,
) -> PendingGuardrailManifestStore:
    return CachedPendingGuardrailManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingGuardrailManifestQuery:
    """Selects pending guardrail manifests. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingGuardrailManifest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingGuardrailManifest]) -> list[PendingGuardrailManifest]:
        matched: list[PendingGuardrailManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_guardrail_manifests(
    store: PendingGuardrailManifestStore,
    query: PendingGuardrailManifestQuery,
) -> list[PendingGuardrailManifest]:
    return query.apply(store.list())


class PendingGuardrailManifestStep(Protocol):
    """One step of the pending guardrail manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingGuardrailManifest, value: float) -> float: ...


@dataclass
class FlaggedPendingGuardrailManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingGuardrailManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamPendingGuardrailManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: PendingGuardrailManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPendingGuardrailManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingGuardrailManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingGuardrailManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingGuardrailManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingGuardrailManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingGuardrailManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingGuardrailManifestEngine:
    """Runs the pending guardrail manifest steps in order and keeps a trace of each."""

    steps: list[PendingGuardrailManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingGuardrailManifest) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingGuardrailManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_guardrail_manifest_engine(flags: Registry) -> PendingGuardrailManifestEngine:
    return PendingGuardrailManifestEngine(
        steps=[FlaggedPendingGuardrailManifestAdjuster(flags=flags, flag="pending-guardrail-manifest-strict", percent=-7.4), OwnerTeamPendingGuardrailManifestAdjuster(factors={"west": 0.82, "south": 1.27}), MinimumPendingGuardrailManifestAdjuster(minimum=21.4), TieredPendingGuardrailManifestAdjuster(bounds=[2734.0, 6436.0], rates=[0.91, 1.07]), RoundingPendingGuardrailManifestAdjuster(step=0.25)],
        trace=[],
        floor=2.2,
        ceiling=62232.7,
    )


@dataclass
class PendingGuardrailManifestReport:
    """Totals of pending guardrail manifests by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_pending_guardrail_manifest_report(
    title: str,
    items: list[PendingGuardrailManifest],
    clock: Clock,
) -> PendingGuardrailManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingGuardrailManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_pending_guardrail_manifest_code(code: str) -> str:
    """Puts a pending guardrail manifest code in its canonical PGM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PGM-"):
        return clean
    return f"PGM-{clean.replace(' ', '-')}"


def probe_pending_guardrail_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-guardrail-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_guardrail_manifest(score: float) -> str:
    """Names the band a pending guardrail manifest score falls in."""
    if score < 49.1:
        return "watch"
    if score < 83.5:
        return "medium"
    if score < 84.9:
        return "ok"
    if score < 90.6:
        return "critical"
    return "minimal"


def pending_guardrail_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54062.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54062.0:
            break
        spent += amount
        accepted += 1
    return accepted
