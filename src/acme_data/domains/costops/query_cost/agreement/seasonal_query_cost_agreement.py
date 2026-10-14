"""Seasonal query cost agreements: the record, its validation rules, stores, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.forecast.chargeback_digest import ChargebackDigest
from acme_data.domains.costops.chargeback.forecast.manual_chargeback_score import classify_manual_chargeback_score
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalQueryCostAgreementStatus(StrEnum):
    """Where a seasonal query cost agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalQueryCostAgreement:
    """One seasonal query cost agreement, with what the planners need to act on it."""

    code: str
    title: str
    row_count: int
    accuracy: float
    notes: str
    dataset_id: str
    null_ratio: float
    rate: float
    status: SeasonalQueryCostAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryCostAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryCostAgreementStatus) -> bool:
        match self.status:
            case SeasonalQueryCostAgreementStatus.NEW:
                return next_ == SeasonalQueryCostAgreementStatus.DONE or next_ == SeasonalQueryCostAgreementStatus.FAILED
            case SeasonalQueryCostAgreementStatus.QUEUED:
                return next_ == SeasonalQueryCostAgreementStatus.DONE
            case SeasonalQueryCostAgreementStatus.RUNNING:
                match next_:
                    case SeasonalQueryCostAgreementStatus.FAILED:
                        return True
                return False
            case SeasonalQueryCostAgreementStatus.DONE:
                match next_:
                    case SeasonalQueryCostAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalQueryCostAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query cost agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(self.rate - self.accuracy, 2)

    def copy(self) -> SeasonalQueryCostAgreement:
        return SeasonalQueryCostAgreement(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            accuracy=self.accuracy,
            notes=self.notes,
            dataset_id=self.dataset_id,
            null_ratio=self.null_ratio,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_query_cost_agreement(code: str, title: str) -> SeasonalQueryCostAgreement:
    """Starts a seasonal query cost agreement in status new."""
    return SeasonalQueryCostAgreement(
        code=code,
        title=title,
        row_count=0,
        accuracy=0.0,
        notes="",
        dataset_id="",
        null_ratio=0.0,
        rate=0.0,
        status=SeasonalQueryCostAgreementStatus.NEW,
    )


class SeasonalQueryCostAgreementRule(Protocol):
    """A rule a seasonal query cost agreement must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQueryCostAgreement) -> list[str]: ...


@dataclass
class SeasonalQueryCostAgreementRequiredCodeRule:
    message: str

    def check(self, item: SeasonalQueryCostAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQueryCostAgreementAllowedNotesRule:
    allowed: list[str]

    def check(self, item: SeasonalQueryCostAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is expired"]
        return []


@dataclass
class SeasonalQueryCostAgreementNotesLengthRule:
    max_length: int

    def check(self, item: SeasonalQueryCostAgreement) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQueryCostAgreementValidator:
    """Runs every rule of a seasonal query cost agreement."""

    rules: list[SeasonalQueryCostAgreementRule]

    def validate(self, item: SeasonalQueryCostAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalQueryCostAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQueryCostAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_query_cost_agreement_validator() -> SeasonalQueryCostAgreementValidator:
    return SeasonalQueryCostAgreementValidator(
        rules=[SeasonalQueryCostAgreementRequiredCodeRule(message="seasonal query cost agreement needs this field"), SeasonalQueryCostAgreementAllowedNotesRule(allowed=[]), SeasonalQueryCostAgreementNotesLengthRule(max_length=1000)],
    )


class SeasonalQueryCostAgreementStore(Protocol):
    """Keeps seasonal query cost agreements by code."""

    def find(self, code: str) -> SeasonalQueryCostAgreement | None: ...

    def save(self, item: SeasonalQueryCostAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQueryCostAgreement]: ...


@dataclass
class MemorySeasonalQueryCostAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQueryCostAgreement]
    order: list[str]

    def find(self, code: str) -> SeasonalQueryCostAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQueryCostAgreement) -> None:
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

    def list(self) -> list[SeasonalQueryCostAgreement]:
        out: list[SeasonalQueryCostAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_query_cost_agreement_store() -> SeasonalQueryCostAgreementStore:
    return MemorySeasonalQueryCostAgreementStore(items={}, order=[])


@dataclass
class CachedSeasonalQueryCostAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQueryCostAgreementStore
    entries: dict[str, SeasonalQueryCostAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQueryCostAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQueryCostAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQueryCostAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQueryCostAgreement]:
        return self.inner.list()


def new_cached_seasonal_query_cost_agreement_store(
    inner: MemorySeasonalQueryCostAgreementStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQueryCostAgreementStore:
    return CachedSeasonalQueryCostAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQueryCostAgreementQuery:
    """Selects seasonal query cost agreements. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQueryCostAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQueryCostAgreement]) -> list[SeasonalQueryCostAgreement]:
        matched: list[SeasonalQueryCostAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_query_cost_agreements(
    store: SeasonalQueryCostAgreementStore,
    query: SeasonalQueryCostAgreementQuery,
) -> list[SeasonalQueryCostAgreement]:
    return query.apply(store.list())


@dataclass
class SeasonalQueryCostAgreementReport:
    """Totals of seasonal query cost agreements by title."""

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


def build_seasonal_query_cost_agreement_report(
    title: str,
    items: list[SeasonalQueryCostAgreement],
    clock: Clock,
) -> SeasonalQueryCostAgreementReport:
    groups: dict[str, list[SeasonalQueryCostAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalQueryCostAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return SeasonalQueryCostAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_query_cost_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def seasonal_query_cost_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35893.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35893.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_chargeback_digests_for_agreement(items: list[ChargebackDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_query_cost_agreements_from_digest(
    items: list[ChargebackDigest],
) -> list[SeasonalQueryCostAgreement]:
    out: list[SeasonalQueryCostAgreement] = []
    for item in items:
        derived = new_seasonal_query_cost_agreement(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_seasonal_query_cost_agreement(item: SeasonalQueryCostAgreement) -> str:
    return classify_manual_chargeback_score(item.weighted_volume())
