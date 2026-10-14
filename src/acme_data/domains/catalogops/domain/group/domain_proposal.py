"""Domain proposals: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainProposalStatus(StrEnum):
    """Where a domain proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DomainProposal:
    """A domain proposal as the domain team keeps it."""

    code: str
    title: str
    schema_version: int
    sequence: int
    created_at: int
    tags: list[str]
    channel: str
    feature_name: str
    category: str
    status: DomainProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DomainProposalStatus) -> bool:
        match self.status:
            case DomainProposalStatus.OPEN:
                match next_:
                    case DomainProposalStatus.RESOLVED:
                        return True
                return False
            case DomainProposalStatus.IN_REVIEW:
                return next_ == DomainProposalStatus.ARCHIVED
            case DomainProposalStatus.RESOLVED:
                match next_:
                    case DomainProposalStatus.ARCHIVED:
                        return True
                return False
            case DomainProposalStatus.REOPENED:
                match next_:
                    case DomainProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'domain proposal'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.schema_version) - float(self.created_at), 2)

    def copy(self) -> DomainProposal:
        return DomainProposal(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            sequence=self.sequence,
            created_at=self.created_at,
            tags=self.tags,
            channel=self.channel,
            feature_name=self.feature_name,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_domain_proposal(code: str, title: str) -> DomainProposal:
    """Starts a domain proposal in status open."""
    return DomainProposal(
        code=code,
        title=title,
        schema_version=0,
        sequence=0,
        created_at=0,
        tags=[],
        channel="",
        feature_name="",
        category="",
        status=DomainProposalStatus.OPEN,
    )


class DomainProposalStore(Protocol):
    """Keeps domain proposals by code."""

    def find(self, code: str) -> DomainProposal | None: ...

    def save(self, item: DomainProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainProposal]: ...


@dataclass
class MemoryDomainProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainProposal]
    order: list[str]

    def find(self, code: str) -> DomainProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainProposal) -> None:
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

    def list(self) -> list[DomainProposal]:
        out: list[DomainProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_proposal_store() -> DomainProposalStore:
    return MemoryDomainProposalStore(items={}, order=[])


@dataclass
class CachedDomainProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainProposalStore
    entries: dict[str, DomainProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainProposal]:
        return self.inner.list()


def new_cached_domain_proposal_store(
    inner: MemoryDomainProposalStore,
    ttl: int,
    clock: Clock,
) -> DomainProposalStore:
    return CachedDomainProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainProposalQuery:
    """Selects domain proposals. Empty fields match all."""

    channel: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainProposal) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainProposal]) -> list[DomainProposal]:
        matched: list[DomainProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_proposals(store: DomainProposalStore, query: DomainProposalQuery) -> list[DomainProposal]:
    return query.apply(store.list())


class DomainProposalStep(Protocol):
    """One step of the domain proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainProposal, value: float) -> float: ...


@dataclass
class TieredDomainProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDomainProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDomainProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDomainProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainProposalCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: DomainProposal, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class DomainProposalEngine:
    """Runs the domain proposal steps in order and keeps a trace of each."""

    steps: list[DomainProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DomainProposal) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[DomainProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_domain_proposal_engine() -> DomainProposalEngine:
    return DomainProposalEngine(
        steps=[TieredDomainProposalAdjuster(bounds=[6098.0, 9260.0], rates=[0.93, 1.07]), CapDomainProposalAdjuster(cap=27375.0), RoundingDomainProposalAdjuster(step=1.0), MinimumDomainProposalAdjuster(minimum=12.4), DomainProposalCreatedAtOffsetAdjuster(weight=0.38)],
        trace=[],
        floor=3.2,
        ceiling=93021.5,
    )


@dataclass
class DomainProposalView:
    """How screens and exports show a domain proposal."""

    code: str
    title: str
    schema_version: str
    sequence_text: str
    created_at: str
    channel: str
    feature_name_text: str
    category: str
    status_label: str


def to_domain_proposal_view(item: DomainProposal) -> DomainProposalView:
    return DomainProposalView(
        code=item.code,
        title=truncate(item.title, 40),
        schema_version=str(item.schema_version),
        sequence_text=str(item.sequence),
        created_at=str(item.created_at),
        channel=item.channel,
        feature_name_text=item.feature_name,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_domain_proposal_views(items: list[DomainProposal]) -> list[DomainProposalView]:
    views: list[DomainProposalView] = []
    for item in items:
        views.append(to_domain_proposal_view(item))
    return views


def sum_domain_proposal_view(view: DomainProposalView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_sequence = int(view.sequence_text)
    parsed_created_at = int(view.created_at)
    return float(parsed_schema_version) + float(parsed_sequence) + float(parsed_created_at)


@dataclass
class DomainProposalReport:
    """Totals of domain proposals by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_domain_proposal_report(title: str, items: list[DomainProposal], clock: Clock) -> DomainProposalReport:
    groups: dict[str, list[DomainProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return DomainProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def domain_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_domain_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
