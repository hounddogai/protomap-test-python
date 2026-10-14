"""Scheduled query plan claims: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledQueryPlanClaimStatus(StrEnum):
    """Where a scheduled query plan claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledQueryPlanClaim:
    """A scheduled query plan claim. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    visible: bool
    notes: str
    margin: float
    quantity: int
    status: ScheduledQueryPlanClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryPlanClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryPlanClaimStatus) -> bool:
        match self.status:
            case ScheduledQueryPlanClaimStatus.OPEN:
                match next_:
                    case ScheduledQueryPlanClaimStatus.IN_REVIEW | ScheduledQueryPlanClaimStatus.REOPENED:
                        return True
                return False
            case ScheduledQueryPlanClaimStatus.IN_REVIEW:
                match next_:
                    case ScheduledQueryPlanClaimStatus.RESOLVED:
                        return True
                return False
            case ScheduledQueryPlanClaimStatus.RESOLVED:
                match next_:
                    case ScheduledQueryPlanClaimStatus.REOPENED:
                        return True
                return False
            case ScheduledQueryPlanClaimStatus.REOPENED:
                return next_ == ScheduledQueryPlanClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledQueryPlanClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query plan claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.quantity) - self.margin, 2)

    def copy(self) -> ScheduledQueryPlanClaim:
        return ScheduledQueryPlanClaim(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            visible=self.visible,
            notes=self.notes,
            margin=self.margin,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_query_plan_claim(code: str, title: str) -> ScheduledQueryPlanClaim:
    """Starts a scheduled query plan claim in status open."""
    return ScheduledQueryPlanClaim(
        code=code,
        title=title,
        threshold=0.0,
        visible=False,
        notes="",
        margin=0.0,
        quantity=0,
        status=ScheduledQueryPlanClaimStatus.OPEN,
    )


class ScheduledQueryPlanClaimRule(Protocol):
    """A rule a scheduled query plan claim must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQueryPlanClaim) -> list[str]: ...


@dataclass
class ScheduledQueryPlanClaimMarginRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledQueryPlanClaim) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledQueryPlanClaimNotesLengthRule:
    max_length: int

    def check(self, item: ScheduledQueryPlanClaim) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQueryPlanClaimRequiredCodeRule:
    message: str

    def check(self, item: ScheduledQueryPlanClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQueryPlanClaimValidator:
    """Runs every rule of a scheduled query plan claim."""

    rules: list[ScheduledQueryPlanClaimRule]

    def validate(self, item: ScheduledQueryPlanClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledQueryPlanClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQueryPlanClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_query_plan_claim_validator() -> ScheduledQueryPlanClaimValidator:
    return ScheduledQueryPlanClaimValidator(
        rules=[ScheduledQueryPlanClaimMarginRangeRule(min=8.0, max=4987.8), ScheduledQueryPlanClaimNotesLengthRule(max_length=3600), ScheduledQueryPlanClaimRequiredCodeRule(message="scheduled query plan claim needs an entry")],
    )


class ScheduledQueryPlanClaimStore(Protocol):
    """Keeps scheduled query plan claims by code."""

    def find(self, code: str) -> ScheduledQueryPlanClaim | None: ...

    def save(self, item: ScheduledQueryPlanClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQueryPlanClaim]: ...


@dataclass
class MemoryScheduledQueryPlanClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQueryPlanClaim]
    order: list[str]

    def find(self, code: str) -> ScheduledQueryPlanClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQueryPlanClaim) -> None:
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

    def list(self) -> list[ScheduledQueryPlanClaim]:
        out: list[ScheduledQueryPlanClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_query_plan_claim_store() -> ScheduledQueryPlanClaimStore:
    return MemoryScheduledQueryPlanClaimStore(items={}, order=[])


@dataclass
class CachedScheduledQueryPlanClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQueryPlanClaimStore
    entries: dict[str, ScheduledQueryPlanClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQueryPlanClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQueryPlanClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQueryPlanClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQueryPlanClaim]:
        return self.inner.list()


def new_cached_scheduled_query_plan_claim_store(
    inner: MemoryScheduledQueryPlanClaimStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQueryPlanClaimStore:
    return CachedScheduledQueryPlanClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQueryPlanClaimQuery:
    """Selects scheduled query plan claims. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQueryPlanClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQueryPlanClaim]) -> list[ScheduledQueryPlanClaim]:
        matched: list[ScheduledQueryPlanClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_query_plan_claims(
    store: ScheduledQueryPlanClaimStore,
    query: ScheduledQueryPlanClaimQuery,
) -> list[ScheduledQueryPlanClaim]:
    return query.apply(store.list())


@dataclass
class ScheduledQueryPlanClaimReport:
    """Totals of scheduled query plan claims by title."""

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


def build_scheduled_query_plan_claim_report(
    title: str,
    items: list[ScheduledQueryPlanClaim],
    clock: Clock,
) -> ScheduledQueryPlanClaimReport:
    groups: dict[str, list[ScheduledQueryPlanClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledQueryPlanClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return ScheduledQueryPlanClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_query_plan_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_scheduled_query_plan_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-query-plan-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_query_plan_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
