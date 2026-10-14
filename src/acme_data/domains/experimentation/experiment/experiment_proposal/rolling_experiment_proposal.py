"""Rolling experiment proposals: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingExperimentProposalStatus(StrEnum):
    """Where a rolling experiment proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingExperimentProposal:
    """One rolling experiment proposal, with what the planners need to act on it."""

    code: str
    label: str
    model_id: str
    category: str
    approved: bool
    grace_days: int
    contact_email: str
    watermark: int
    status: RollingExperimentProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExperimentProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingExperimentProposalStatus) -> bool:
        match self.status:
            case RollingExperimentProposalStatus.DRAFT:
                match next_:
                    case RollingExperimentProposalStatus.ACTIVE | RollingExperimentProposalStatus.CLOSED:
                        return True
                return False
            case RollingExperimentProposalStatus.PENDING:
                return next_ == RollingExperimentProposalStatus.ACTIVE or next_ == RollingExperimentProposalStatus.SUSPENDED
            case RollingExperimentProposalStatus.ACTIVE:
                return next_ == RollingExperimentProposalStatus.CLOSED
            case RollingExperimentProposalStatus.SUSPENDED:
                match next_:
                    case RollingExperimentProposalStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingExperimentProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling experiment proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(float(self.watermark) + float(self.grace_days), 2)

    def copy(self) -> RollingExperimentProposal:
        return RollingExperimentProposal(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            category=self.category,
            approved=self.approved,
            grace_days=self.grace_days,
            contact_email=self.contact_email,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_experiment_proposal(code: str, label: str) -> RollingExperimentProposal:
    """Starts a rolling experiment proposal in status draft."""
    return RollingExperimentProposal(
        code=code,
        label=label,
        model_id="",
        category="",
        approved=False,
        grace_days=0,
        contact_email="",
        watermark=0,
        status=RollingExperimentProposalStatus.DRAFT,
    )


class RollingExperimentProposalStore(Protocol):
    """Keeps rolling experiment proposals by code."""

    def find(self, code: str) -> RollingExperimentProposal | None: ...

    def save(self, item: RollingExperimentProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingExperimentProposal]: ...


@dataclass
class MemoryRollingExperimentProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingExperimentProposal]
    order: list[str]

    def find(self, code: str) -> RollingExperimentProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingExperimentProposal) -> None:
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

    def list(self) -> list[RollingExperimentProposal]:
        out: list[RollingExperimentProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_experiment_proposal_store() -> RollingExperimentProposalStore:
    return MemoryRollingExperimentProposalStore(items={}, order=[])


@dataclass
class CachedRollingExperimentProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingExperimentProposalStore
    entries: dict[str, RollingExperimentProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingExperimentProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingExperimentProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingExperimentProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingExperimentProposal]:
        return self.inner.list()


def new_cached_rolling_experiment_proposal_store(
    inner: MemoryRollingExperimentProposalStore,
    ttl: int,
    clock: Clock,
) -> RollingExperimentProposalStore:
    return CachedRollingExperimentProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingExperimentProposalQuery:
    """Selects rolling experiment proposals. Empty fields match all."""

    category: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingExperimentProposal) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingExperimentProposal]) -> list[RollingExperimentProposal]:
        matched: list[RollingExperimentProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_experiment_proposals(
    store: RollingExperimentProposalStore,
    query: RollingExperimentProposalQuery,
) -> list[RollingExperimentProposal]:
    return query.apply(store.list())


class RollingExperimentProposalAdjuster(Protocol):
    """One step of the rolling experiment proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExperimentProposal, value: float) -> float: ...


@dataclass
class TieredRollingExperimentProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingExperimentProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryRollingExperimentProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: RollingExperimentProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollingExperimentProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingExperimentProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingExperimentProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingExperimentProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingExperimentProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingExperimentProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingExperimentProposalEngine:
    """Runs the rolling experiment proposal steps in order and keeps a trace of each."""

    steps: list[RollingExperimentProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingExperimentProposal) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[RollingExperimentProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_experiment_proposal_engine(flags: Registry) -> RollingExperimentProposalEngine:
    return RollingExperimentProposalEngine(
        steps=[TieredRollingExperimentProposalAdjuster(bounds=[322.0, 4639.0, 5999.0, 9886.0], rates=[0.81, 0.83, 0.91, 0.91]), CategoryRollingExperimentProposalAdjuster(factors={"west": 1.38, "south": 0.81, "central": 0.97}), FlaggedRollingExperimentProposalAdjuster(flags=flags, flag="rolling-experiment-proposal-seasonal", percent=-5.4), RoundingRollingExperimentProposalAdjuster(step=0.1), PercentRollingExperimentProposalAdjuster(percent=13.1)],
        trace=[],
        floor=4.2,
        ceiling=40112.2,
    )


@dataclass
class RollingExperimentProposalView:
    """How screens and exports show a rolling experiment proposal."""

    code: str
    label: str
    model_id_text: str
    category: str
    approved: str
    grace_days: str
    contact_email: str
    watermark: str
    status_label: str


def to_rolling_experiment_proposal_view(item: RollingExperimentProposal) -> RollingExperimentProposalView:
    return RollingExperimentProposalView(
        code=item.code,
        label=item.label,
        model_id_text=truncate(item.model_id, 64),
        category=truncate(item.category, 80),
        approved=f"{item.approved}",
        grace_days=str(item.grace_days),
        contact_email=truncate(item.contact_email, 40),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_experiment_proposal_views(
    items: list[RollingExperimentProposal],
) -> list[RollingExperimentProposalView]:
    views: list[RollingExperimentProposalView] = []
    for item in items:
        views.append(to_rolling_experiment_proposal_view(item))
    return views


def sum_rolling_experiment_proposal_view(view: RollingExperimentProposalView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_watermark = int(view.watermark)
    return float(parsed_grace_days) + float(parsed_watermark)


@dataclass
class RollingExperimentProposalReport:
    """Totals of rolling experiment proposals by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_rolling_experiment_proposal_report(
    title: str,
    items: list[RollingExperimentProposal],
    clock: Clock,
) -> RollingExperimentProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollingExperimentProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rolling_experiment_proposal_code(code: str) -> str:
    """Puts a rolling experiment proposal code in its canonical REP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REP-"):
        return clean
    return f"REP-{clean.replace(' ', '-')}"


def rolling_experiment_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def rolling_experiment_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def rolling_experiment_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
