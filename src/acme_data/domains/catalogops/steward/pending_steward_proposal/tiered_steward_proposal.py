"""Tiered steward proposals: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredStewardProposalStatus(StrEnum):
    """Where a tiered steward proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredStewardProposal:
    """One tiered steward proposal, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    ratio: float
    version: int
    ends_at: int
    pinned: bool
    starts_at: int
    status: TieredStewardProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredStewardProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredStewardProposalStatus) -> bool:
        match self.status:
            case TieredStewardProposalStatus.OPEN:
                return next_ == TieredStewardProposalStatus.ARCHIVED
            case TieredStewardProposalStatus.IN_REVIEW:
                return next_ == TieredStewardProposalStatus.REOPENED or next_ == TieredStewardProposalStatus.ARCHIVED
            case TieredStewardProposalStatus.RESOLVED:
                return next_ == TieredStewardProposalStatus.REOPENED
            case TieredStewardProposalStatus.REOPENED:
                match next_:
                    case TieredStewardProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredStewardProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered steward proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.starts_at) + float(self.version), 2)

    def copy(self) -> TieredStewardProposal:
        return TieredStewardProposal(
            code=self.code,
            title=self.title,
            description=self.description,
            ratio=self.ratio,
            version=self.version,
            ends_at=self.ends_at,
            pinned=self.pinned,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_steward_proposal(code: str, title: str) -> TieredStewardProposal:
    """Starts a tiered steward proposal in status open."""
    return TieredStewardProposal(
        code=code,
        title=title,
        description="",
        ratio=0.0,
        version=0,
        ends_at=0,
        pinned=False,
        starts_at=0,
        status=TieredStewardProposalStatus.OPEN,
    )


class TieredStewardProposalRule(Protocol):
    """A rule a tiered steward proposal must pass. Check returns its problems, or none."""

    def check(self, item: TieredStewardProposal) -> list[str]: ...


@dataclass
class TieredStewardProposalRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredStewardProposal) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredStewardProposalDescriptionLengthRule:
    max_length: int

    def check(self, item: TieredStewardProposal) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredStewardProposalStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredStewardProposal) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class TieredStewardProposalTitleLengthRule:
    max_length: int

    def check(self, item: TieredStewardProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredStewardProposalRequiredDescriptionRule:
    message: str

    def check(self, item: TieredStewardProposal) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredStewardProposalValidator:
    """Runs every rule of a tiered steward proposal."""

    rules: list[TieredStewardProposalRule]

    def validate(self, item: TieredStewardProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredStewardProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredStewardProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_steward_proposal_validator() -> TieredStewardProposalValidator:
    return TieredStewardProposalValidator(
        rules=[TieredStewardProposalRatioRangeRule(min=1.8, max=1231.6), TieredStewardProposalDescriptionLengthRule(max_length=32), TieredStewardProposalStartsAtRangeRule(min=255, max=3600), TieredStewardProposalTitleLengthRule(max_length=3600), TieredStewardProposalRequiredDescriptionRule(message="tiered steward proposal needs an entry")],
    )


class TieredStewardProposalStore(Protocol):
    """Keeps tiered steward proposals by code."""

    def find(self, code: str) -> TieredStewardProposal | None: ...

    def save(self, item: TieredStewardProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredStewardProposal]: ...


@dataclass
class MemoryTieredStewardProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredStewardProposal]
    order: list[str]

    def find(self, code: str) -> TieredStewardProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredStewardProposal) -> None:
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

    def list(self) -> list[TieredStewardProposal]:
        out: list[TieredStewardProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_steward_proposal_store() -> TieredStewardProposalStore:
    return MemoryTieredStewardProposalStore(items={}, order=[])


@dataclass
class CachedTieredStewardProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredStewardProposalStore
    entries: dict[str, TieredStewardProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredStewardProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredStewardProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredStewardProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredStewardProposal]:
        return self.inner.list()


def new_cached_tiered_steward_proposal_store(
    inner: MemoryTieredStewardProposalStore,
    ttl: int,
    clock: Clock,
) -> TieredStewardProposalStore:
    return CachedTieredStewardProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredStewardProposalQuery:
    """Selects tiered steward proposals. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredStewardProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredStewardProposal]) -> list[TieredStewardProposal]:
        matched: list[TieredStewardProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_steward_proposals(
    store: TieredStewardProposalStore,
    query: TieredStewardProposalQuery,
) -> list[TieredStewardProposal]:
    return query.apply(store.list())


@dataclass
class TieredStewardProposalView:
    """How screens and exports show a tiered steward proposal."""

    code: str
    title_text: str
    description: str
    ratio: str
    version_text: str
    ends_at: str
    pinned: str
    starts_at_text: str
    status_label: str


def to_tiered_steward_proposal_view(item: TieredStewardProposal) -> TieredStewardProposalView:
    return TieredStewardProposalView(
        code=item.code,
        title_text=truncate(item.title, 80),
        description=item.description,
        ratio=format(item.ratio, ".2f"),
        version_text=str(item.version),
        ends_at=str(item.ends_at),
        pinned=f"{item.pinned}",
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_steward_proposal_views(items: list[TieredStewardProposal]) -> list[TieredStewardProposalView]:
    views: list[TieredStewardProposalView] = []
    for item in items:
        views.append(to_tiered_steward_proposal_view(item))
    return views


def sum_tiered_steward_proposal_view(view: TieredStewardProposalView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_version = int(view.version_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_ratio + float(parsed_version) + float(parsed_ends_at)


@dataclass
class TieredStewardProposalReport:
    """Totals of tiered steward proposals by title."""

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


def build_tiered_steward_proposal_report(
    title: str,
    items: list[TieredStewardProposal],
    clock: Clock,
) -> TieredStewardProposalReport:
    groups: dict[str, list[TieredStewardProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredStewardProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return TieredStewardProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_steward_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_steward_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
