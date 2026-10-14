"""Chargeback proposals: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackProposalStatus(StrEnum):
    """Where a chargeback proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ChargebackProposal:
    """A chargeback proposal. Its code is unique within a tenant."""

    code: str
    label: str
    active: bool
    approved: bool
    checksum: str
    contact_email: str
    dataset_id: str
    amount: float
    status: ChargebackProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ChargebackProposalStatus) -> bool:
        match self.status:
            case ChargebackProposalStatus.DRAFT:
                match next_:
                    case ChargebackProposalStatus.SUSPENDED | ChargebackProposalStatus.CLOSED:
                        return True
                return False
            case ChargebackProposalStatus.PENDING:
                match next_:
                    case ChargebackProposalStatus.SUSPENDED | ChargebackProposalStatus.CLOSED:
                        return True
                return False
            case ChargebackProposalStatus.ACTIVE:
                return next_ == ChargebackProposalStatus.CLOSED
            case ChargebackProposalStatus.SUSPENDED:
                return next_ == ChargebackProposalStatus.CLOSED
        return False

    def move_to(self, next_: ChargebackProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> ChargebackProposal:
        return ChargebackProposal(
            code=self.code,
            label=self.label,
            active=self.active,
            approved=self.approved,
            checksum=self.checksum,
            contact_email=self.contact_email,
            dataset_id=self.dataset_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_proposal(code: str, label: str) -> ChargebackProposal:
    """Starts a chargeback proposal in status draft."""
    return ChargebackProposal(
        code=code,
        label=label,
        active=False,
        approved=False,
        checksum="",
        contact_email="",
        dataset_id="",
        amount=0.0,
        status=ChargebackProposalStatus.DRAFT,
    )


class ChargebackProposalStore(Protocol):
    """Keeps chargeback proposals by code."""

    def find(self, code: str) -> ChargebackProposal | None: ...

    def save(self, item: ChargebackProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackProposal]: ...


@dataclass
class MemoryChargebackProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackProposal]
    order: list[str]

    def find(self, code: str) -> ChargebackProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackProposal) -> None:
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

    def list(self) -> list[ChargebackProposal]:
        out: list[ChargebackProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_proposal_store() -> ChargebackProposalStore:
    return MemoryChargebackProposalStore(items={}, order=[])


@dataclass
class CachedChargebackProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackProposalStore
    entries: dict[str, ChargebackProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackProposal]:
        return self.inner.list()


def new_cached_chargeback_proposal_store(
    inner: MemoryChargebackProposalStore,
    ttl: int,
    clock: Clock,
) -> ChargebackProposalStore:
    return CachedChargebackProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackProposalQuery:
    """Selects chargeback proposals. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackProposal]) -> list[ChargebackProposal]:
        matched: list[ChargebackProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_proposals(
    store: ChargebackProposalStore,
    query: ChargebackProposalQuery,
) -> list[ChargebackProposal]:
    return query.apply(store.list())


class ChargebackProposalModifier(Protocol):
    """One step of the chargeback proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackProposal, value: float) -> float: ...


@dataclass
class LabelChargebackProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ChargebackProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredChargebackProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedChargebackProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingChargebackProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentChargebackProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapChargebackProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChargebackProposalEngine:
    """Runs the chargeback proposal steps in order and keeps a trace of each."""

    steps: list[ChargebackProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ChargebackProposal) -> float:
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

    def evaluate_all(self, items: list[ChargebackProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_chargeback_proposal_engine(flags: Registry) -> ChargebackProposalEngine:
    return ChargebackProposalEngine(
        steps=[LabelChargebackProposalAdjuster(factors={"east": 0.74, "retail": 0.79, "central": 1.04}), TieredChargebackProposalAdjuster(bounds=[4132.0, 7258.0], rates=[1.01, 0.83]), FlaggedChargebackProposalAdjuster(flags=flags, flag="chargeback-proposal-rolling", percent=-7.7), RoundingChargebackProposalAdjuster(step=0.05), PercentChargebackProposalAdjuster(percent=-24.7), CapChargebackProposalAdjuster(cap=21971.0)],
        trace=[],
        floor=3.9,
        ceiling=79461.0,
    )


@dataclass
class ChargebackProposalView:
    """How screens and exports show a chargeback proposal."""

    code: str
    label: str
    active: str
    approved: str
    checksum: str
    contact_email_text: str
    dataset_id: str
    amount_text: str
    status_label: str


def to_chargeback_proposal_view(item: ChargebackProposal) -> ChargebackProposalView:
    return ChargebackProposalView(
        code=item.code,
        label=item.label,
        active=f"{item.active}",
        approved=f"{item.approved}",
        checksum=item.checksum,
        contact_email_text=truncate(item.contact_email, 40),
        dataset_id=item.dataset_id,
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_proposal_views(items: list[ChargebackProposal]) -> list[ChargebackProposalView]:
    views: list[ChargebackProposalView] = []
    for item in items:
        views.append(to_chargeback_proposal_view(item))
    return views


def sum_chargeback_proposal_view(view: ChargebackProposalView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class ChargebackProposalReport:
    """Totals of chargeback proposals by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_chargeback_proposal_report(
    title: str,
    items: list[ChargebackProposal],
    clock: Clock,
) -> ChargebackProposalReport:
    groups: dict[str, list[ChargebackProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ChargebackProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def chargeback_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_chargeback_proposal_code(code: str) -> str:
    """Puts a chargeback proposal code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"


def probe_chargeback_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("chargeback-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def chargeback_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20316.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20316.0:
            break
        spent += amount
        accepted += 1
    return accepted
