"""Pending glossary term cycles: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.domain_group.regional_domain_rule import regional_domain_rule_weight
from acme_data.domains.catalogops.domain.domain_group.strict_domain_mapping import StrictDomainMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingGlossaryTermCycleStatus(StrEnum):
    """Where a pending glossary term cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingGlossaryTermCycle:
    """The record of a pending glossary term cycle and its current status."""

    code: str
    name: str
    segment: str
    job_id: str
    archived: bool
    drift: float
    active: bool
    status: PendingGlossaryTermCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingGlossaryTermCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingGlossaryTermCycleStatus) -> bool:
        match self.status:
            case PendingGlossaryTermCycleStatus.REQUESTED:
                return next_ == PendingGlossaryTermCycleStatus.REVOKED
            case PendingGlossaryTermCycleStatus.GRANTED:
                match next_:
                    case PendingGlossaryTermCycleStatus.EXPIRED:
                        return True
                return False
            case PendingGlossaryTermCycleStatus.REVOKED:
                match next_:
                    case PendingGlossaryTermCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingGlossaryTermCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending glossary term cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending glossary term cycle'} {self.code}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> PendingGlossaryTermCycle:
        return PendingGlossaryTermCycle(
            code=self.code,
            name=self.name,
            segment=self.segment,
            job_id=self.job_id,
            archived=self.archived,
            drift=self.drift,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_glossary_term_cycle(code: str, name: str) -> PendingGlossaryTermCycle:
    """Starts a pending glossary term cycle in status requested."""
    return PendingGlossaryTermCycle(
        code=code,
        name=name,
        segment="",
        job_id="",
        archived=False,
        drift=0.0,
        active=False,
        status=PendingGlossaryTermCycleStatus.REQUESTED,
    )


class PendingGlossaryTermCycleStore(Protocol):
    """Keeps pending glossary term cycles by code."""

    def find(self, code: str) -> PendingGlossaryTermCycle | None: ...

    def save(self, item: PendingGlossaryTermCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingGlossaryTermCycle]: ...


@dataclass
class MemoryPendingGlossaryTermCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingGlossaryTermCycle]
    order: list[str]

    def find(self, code: str) -> PendingGlossaryTermCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingGlossaryTermCycle) -> None:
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

    def list(self) -> list[PendingGlossaryTermCycle]:
        out: list[PendingGlossaryTermCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_glossary_term_cycle_store() -> PendingGlossaryTermCycleStore:
    return MemoryPendingGlossaryTermCycleStore(items={}, order=[])


@dataclass
class CachedPendingGlossaryTermCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingGlossaryTermCycleStore
    entries: dict[str, PendingGlossaryTermCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingGlossaryTermCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingGlossaryTermCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingGlossaryTermCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingGlossaryTermCycle]:
        return self.inner.list()


def new_cached_pending_glossary_term_cycle_store(
    inner: MemoryPendingGlossaryTermCycleStore,
    ttl: int,
    clock: Clock,
) -> PendingGlossaryTermCycleStore:
    return CachedPendingGlossaryTermCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingGlossaryTermCycleQuery:
    """Selects pending glossary term cycles. Empty fields match all."""

    segment: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingGlossaryTermCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingGlossaryTermCycle]) -> list[PendingGlossaryTermCycle]:
        matched: list[PendingGlossaryTermCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_glossary_term_cycles(
    store: PendingGlossaryTermCycleStore,
    query: PendingGlossaryTermCycleQuery,
) -> list[PendingGlossaryTermCycle]:
    return query.apply(store.list())


class PendingGlossaryTermCycleAdjuster(Protocol):
    """One step of the pending glossary term cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingGlossaryTermCycle, value: float) -> float: ...


@dataclass
class FlaggedPendingGlossaryTermCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingGlossaryTermCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingGlossaryTermCycleDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: PendingGlossaryTermCycle, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CapPendingGlossaryTermCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingGlossaryTermCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingGlossaryTermCycleEngine:
    """Runs the pending glossary term cycle steps in order and keeps a trace of each."""

    steps: list[PendingGlossaryTermCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingGlossaryTermCycle) -> float:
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

    def evaluate_all(self, items: list[PendingGlossaryTermCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_glossary_term_cycle_engine(flags: Registry) -> PendingGlossaryTermCycleEngine:
    return PendingGlossaryTermCycleEngine(
        steps=[FlaggedPendingGlossaryTermCycleAdjuster(flags=flags, flag="pending-glossary-term-cycle-strict", percent=3.7), PendingGlossaryTermCycleDriftOffsetAdjuster(weight=0.15), CapPendingGlossaryTermCycleAdjuster(cap=2421.0)],
        trace=[],
        floor=2.5,
        ceiling=50974.5,
    )


@dataclass
class PendingGlossaryTermCycleView:
    """How screens and exports show a pending glossary term cycle."""

    code: str
    name: str
    segment_text: str
    job_id: str
    archived_text: str
    drift_text: str
    active_text: str
    status_label: str


def to_pending_glossary_term_cycle_view(item: PendingGlossaryTermCycle) -> PendingGlossaryTermCycleView:
    return PendingGlossaryTermCycleView(
        code=truncate(item.code, 64),
        name=item.name,
        segment_text=truncate(item.segment, 120),
        job_id=item.job_id,
        archived_text=f"{item.archived}",
        drift_text=format(item.drift, ".2f"),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_pending_glossary_term_cycle_views(
    items: list[PendingGlossaryTermCycle],
) -> list[PendingGlossaryTermCycleView]:
    views: list[PendingGlossaryTermCycleView] = []
    for item in items:
        views.append(to_pending_glossary_term_cycle_view(item))
    return views


def sum_pending_glossary_term_cycle_view(view: PendingGlossaryTermCycleView) -> float:
    parsed_drift = float(view.drift_text)
    return parsed_drift


@dataclass
class PendingGlossaryTermCycleReport:
    """Totals of pending glossary term cycles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_pending_glossary_term_cycle_report(
    title: str,
    items: list[PendingGlossaryTermCycle],
    clock: Clock,
) -> PendingGlossaryTermCycleReport:
    groups: dict[str, list[PendingGlossaryTermCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingGlossaryTermCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingGlossaryTermCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_glossary_term_cycle(score: float) -> str:
    """Names the band a pending glossary term cycle score falls in."""
    if score < 1.6:
        return "minimal"
    if score < 84.3:
        return "high"
    if score < 92.3:
        return "critical"
    return "elevated"


def merge_pending_glossary_term_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_pending_glossary_term_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-glossary-term-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_domain_mappings_for_cycle(items: list[StrictDomainMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_pending_glossary_term_cycles_from_mapping(
    items: list[StrictDomainMapping],
) -> list[PendingGlossaryTermCycle]:
    out: list[PendingGlossaryTermCycle] = []
    for item in items:
        derived = new_pending_glossary_term_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_pending_glossary_term_cycle(item: PendingGlossaryTermCycle) -> float:
    return regional_domain_rule_weight(4, True)
