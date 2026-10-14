"""Seasonal snapshot proposals: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalSnapshotProposalStatus(StrEnum):
    """Where a seasonal snapshot proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalSnapshotProposal:
    """A seasonal snapshot proposal. Its code is unique within a tenant."""

    code: str
    name: str
    dataset_id: str
    cost: float
    locale: str
    status: SeasonalSnapshotProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSnapshotProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSnapshotProposalStatus) -> bool:
        match self.status:
            case SeasonalSnapshotProposalStatus.IDLE:
                match next_:
                    case SeasonalSnapshotProposalStatus.DRAINING | SeasonalSnapshotProposalStatus.STOPPED:
                        return True
                return False
            case SeasonalSnapshotProposalStatus.WARMING:
                match next_:
                    case SeasonalSnapshotProposalStatus.STOPPED:
                        return True
                return False
            case SeasonalSnapshotProposalStatus.READY:
                match next_:
                    case SeasonalSnapshotProposalStatus.DRAINING | SeasonalSnapshotProposalStatus.STOPPED:
                        return True
                return False
            case SeasonalSnapshotProposalStatus.DRAINING:
                match next_:
                    case SeasonalSnapshotProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalSnapshotProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal snapshot proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal snapshot proposal'} {self.code}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> SeasonalSnapshotProposal:
        return SeasonalSnapshotProposal(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            cost=self.cost,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_snapshot_proposal(code: str, name: str) -> SeasonalSnapshotProposal:
    """Starts a seasonal snapshot proposal in status idle."""
    return SeasonalSnapshotProposal(
        code=code,
        name=name,
        dataset_id="",
        cost=0.0,
        locale="",
        status=SeasonalSnapshotProposalStatus.IDLE,
    )


class SeasonalSnapshotProposalRule(Protocol):
    """A rule a seasonal snapshot proposal must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSnapshotProposal) -> list[str]: ...


@dataclass
class SeasonalSnapshotProposalNameLengthRule:
    max_length: int

    def check(self, item: SeasonalSnapshotProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSnapshotProposalDatasetIdLengthRule:
    max_length: int

    def check(self, item: SeasonalSnapshotProposal) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSnapshotProposalCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalSnapshotProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalSnapshotProposalRequiredCodeRule:
    message: str

    def check(self, item: SeasonalSnapshotProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSnapshotProposalRequiredLocaleRule:
    message: str

    def check(self, item: SeasonalSnapshotProposal) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSnapshotProposalValidator:
    """Runs every rule of a seasonal snapshot proposal."""

    rules: list[SeasonalSnapshotProposalRule]

    def validate(self, item: SeasonalSnapshotProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalSnapshotProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSnapshotProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_snapshot_proposal_validator() -> SeasonalSnapshotProposalValidator:
    return SeasonalSnapshotProposalValidator(
        rules=[SeasonalSnapshotProposalNameLengthRule(max_length=32), SeasonalSnapshotProposalDatasetIdLengthRule(max_length=1000), SeasonalSnapshotProposalCodePrefixRule(prefix="REF"), SeasonalSnapshotProposalRequiredCodeRule(message="seasonal snapshot proposal needs a value"), SeasonalSnapshotProposalRequiredLocaleRule(message="seasonal snapshot proposal needs this field")],
    )


class SeasonalSnapshotProposalStore(Protocol):
    """Keeps seasonal snapshot proposals by code."""

    def find(self, code: str) -> SeasonalSnapshotProposal | None: ...

    def save(self, item: SeasonalSnapshotProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSnapshotProposal]: ...


@dataclass
class MemorySeasonalSnapshotProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSnapshotProposal]
    order: list[str]

    def find(self, code: str) -> SeasonalSnapshotProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSnapshotProposal) -> None:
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

    def list(self) -> list[SeasonalSnapshotProposal]:
        out: list[SeasonalSnapshotProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_snapshot_proposal_store() -> SeasonalSnapshotProposalStore:
    return MemorySeasonalSnapshotProposalStore(items={}, order=[])


@dataclass
class CachedSeasonalSnapshotProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSnapshotProposalStore
    entries: dict[str, SeasonalSnapshotProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSnapshotProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSnapshotProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSnapshotProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSnapshotProposal]:
        return self.inner.list()


def new_cached_seasonal_snapshot_proposal_store(
    inner: MemorySeasonalSnapshotProposalStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSnapshotProposalStore:
    return CachedSeasonalSnapshotProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSnapshotProposalQuery:
    """Selects seasonal snapshot proposals. Empty fields match all."""

    locale: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSnapshotProposal) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSnapshotProposal]) -> list[SeasonalSnapshotProposal]:
        matched: list[SeasonalSnapshotProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_snapshot_proposals(
    store: SeasonalSnapshotProposalStore,
    query: SeasonalSnapshotProposalQuery,
) -> list[SeasonalSnapshotProposal]:
    return query.apply(store.list())


@dataclass
class SeasonalSnapshotProposalReport:
    """Totals of seasonal snapshot proposals by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_seasonal_snapshot_proposal_report(
    title: str,
    items: list[SeasonalSnapshotProposal],
    clock: Clock,
) -> SeasonalSnapshotProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalSnapshotProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_snapshot_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_seasonal_snapshot_proposal(score: float) -> str:
    """Names the band a seasonal snapshot proposal score falls in."""
    if score < 31.0:
        return "medium"
    if score < 47.7:
        return "elevated"
    if score < 52.4:
        return "ok"
    if score < 68.8:
        return "critical"
    return "minimal"


def seasonal_snapshot_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47352.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47352.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_snapshot_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
