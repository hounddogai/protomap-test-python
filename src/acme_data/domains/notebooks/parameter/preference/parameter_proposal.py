"""Parameter proposals: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ParameterProposalStatus(StrEnum):
    """Where a parameter proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterProposal:
    """One parameter proposal, with what the planners need to act on it."""

    code: str
    name: str
    approved: bool
    quantity: int
    external_ref: str
    null_ratio: float
    status: ParameterProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterProposalStatus) -> bool:
        match self.status:
            case ParameterProposalStatus.REQUESTED:
                match next_:
                    case ParameterProposalStatus.REVOKED:
                        return True
                return False
            case ParameterProposalStatus.GRANTED:
                return next_ == ParameterProposalStatus.REVOKED or next_ == ParameterProposalStatus.EXPIRED
            case ParameterProposalStatus.REVOKED:
                match next_:
                    case ParameterProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(self.null_ratio - float(self.quantity), 2)

    def copy(self) -> ParameterProposal:
        return ParameterProposal(
            code=self.code,
            name=self.name,
            approved=self.approved,
            quantity=self.quantity,
            external_ref=self.external_ref,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_parameter_proposal(code: str, name: str) -> ParameterProposal:
    """Starts a parameter proposal in status requested."""
    return ParameterProposal(
        code=code,
        name=name,
        approved=False,
        quantity=0,
        external_ref="",
        null_ratio=0.0,
        status=ParameterProposalStatus.REQUESTED,
    )


class ParameterProposalStore(Protocol):
    """Keeps parameter proposals by code."""

    def find(self, code: str) -> ParameterProposal | None: ...

    def save(self, item: ParameterProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterProposal]: ...


@dataclass
class MemoryParameterProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterProposal]
    order: list[str]

    def find(self, code: str) -> ParameterProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterProposal) -> None:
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

    def list(self) -> list[ParameterProposal]:
        out: list[ParameterProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_proposal_store() -> ParameterProposalStore:
    return MemoryParameterProposalStore(items={}, order=[])


@dataclass
class CachedParameterProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterProposalStore
    entries: dict[str, ParameterProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterProposal]:
        return self.inner.list()


def new_cached_parameter_proposal_store(
    inner: MemoryParameterProposalStore,
    ttl: int,
    clock: Clock,
) -> ParameterProposalStore:
    return CachedParameterProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterProposalQuery:
    """Selects parameter proposals. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterProposal]) -> list[ParameterProposal]:
        matched: list[ParameterProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_proposals(
    store: ParameterProposalStore,
    query: ParameterProposalQuery,
) -> list[ParameterProposal]:
    return query.apply(store.list())


class ParameterProposalModifier(Protocol):
    """One step of the parameter proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterProposal, value: float) -> float: ...


@dataclass
class TieredParameterProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumParameterProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ParameterProposalNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: ParameterProposal, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingParameterProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ParameterProposalEngine:
    """Runs the parameter proposal steps in order and keeps a trace of each."""

    steps: list[ParameterProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ParameterProposal) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ParameterProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_parameter_proposal_engine() -> ParameterProposalEngine:
    return ParameterProposalEngine(
        steps=[TieredParameterProposalAdjuster(bounds=[5965.0, 6771.0], rates=[1.05, 0.93]), MinimumParameterProposalAdjuster(minimum=16.2), ParameterProposalNullRatioOffsetAdjuster(weight=1.5), RoundingParameterProposalAdjuster(step=1.0)],
        trace=[],
        floor=4.2,
        ceiling=36133.6,
    )


@dataclass
class ParameterProposalView:
    """How screens and exports show a parameter proposal."""

    code: str
    name: str
    approved: str
    quantity: str
    external_ref: str
    null_ratio: str
    status_label: str


def to_parameter_proposal_view(item: ParameterProposal) -> ParameterProposalView:
    return ParameterProposalView(
        code=item.code,
        name=item.name,
        approved=f"{item.approved}",
        quantity=str(item.quantity),
        external_ref=item.external_ref,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_proposal_views(items: list[ParameterProposal]) -> list[ParameterProposalView]:
    views: list[ParameterProposalView] = []
    for item in items:
        views.append(to_parameter_proposal_view(item))
    return views


def sum_parameter_proposal_view(view: ParameterProposalView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_quantity) + parsed_null_ratio


@dataclass
class ParameterProposalReport:
    """Totals of parameter proposals by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_parameter_proposal_report(
    title: str,
    items: list[ParameterProposal],
    clock: Clock,
) -> ParameterProposalReport:
    groups: dict[str, list[ParameterProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ParameterProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def parameter_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30558.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30558.0:
            break
        spent += amount
        accepted += 1
    return accepted


def parameter_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def parameter_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_parameter_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
