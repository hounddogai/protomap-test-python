"""Fallback query cost claims: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackQueryCostClaimStatus(StrEnum):
    """Where a fallback query cost claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackQueryCostClaim:
    """A fallback query cost claim as the query cost team keeps it."""

    code: str
    title: str
    cost: float
    tags: list[str]
    ceiling: float
    amount: float
    accuracy: float
    maximum: float
    status: FallbackQueryCostClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryCostClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryCostClaimStatus) -> bool:
        match self.status:
            case FallbackQueryCostClaimStatus.PLANNED:
                return next_ == FallbackQueryCostClaimStatus.SCHEDULED
            case FallbackQueryCostClaimStatus.SCHEDULED:
                match next_:
                    case FallbackQueryCostClaimStatus.IN_PROGRESS | FallbackQueryCostClaimStatus.CANCELLED:
                        return True
                return False
            case FallbackQueryCostClaimStatus.IN_PROGRESS:
                match next_:
                    case FallbackQueryCostClaimStatus.CANCELLED:
                        return True
                return False
            case FallbackQueryCostClaimStatus.COMPLETED:
                return next_ == FallbackQueryCostClaimStatus.CANCELLED
        return False

    def move_to(self, next_: FallbackQueryCostClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query cost claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(self.maximum * self.cost, 2)

    def copy(self) -> FallbackQueryCostClaim:
        return FallbackQueryCostClaim(
            code=self.code,
            title=self.title,
            cost=self.cost,
            tags=self.tags,
            ceiling=self.ceiling,
            amount=self.amount,
            accuracy=self.accuracy,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_query_cost_claim(code: str, title: str) -> FallbackQueryCostClaim:
    """Starts a fallback query cost claim in status planned."""
    return FallbackQueryCostClaim(
        code=code,
        title=title,
        cost=0.0,
        tags=[],
        ceiling=0.0,
        amount=0.0,
        accuracy=0.0,
        maximum=0.0,
        status=FallbackQueryCostClaimStatus.PLANNED,
    )


class FallbackQueryCostClaimRule(Protocol):
    """A rule a fallback query cost claim must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryCostClaim) -> list[str]: ...


@dataclass
class FallbackQueryCostClaimTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: FallbackQueryCostClaim) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class FallbackQueryCostClaimAmountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackQueryCostClaim) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackQueryCostClaimCeilingRangeRule:
    min: float
    max: float

    def check(self, item: FallbackQueryCostClaim) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackQueryCostClaimValidator:
    """Runs every rule of a fallback query cost claim."""

    rules: list[FallbackQueryCostClaimRule]

    def validate(self, item: FallbackQueryCostClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackQueryCostClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryCostClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_cost_claim_validator() -> FallbackQueryCostClaimValidator:
    return FallbackQueryCostClaimValidator(
        rules=[FallbackQueryCostClaimTagsLimitRule(max_count=86400, banned=["batched"]), FallbackQueryCostClaimAmountRangeRule(min=5.5, max=3988.0), FallbackQueryCostClaimCeilingRangeRule(min=6.5, max=3650.1)],
    )


class FallbackQueryCostClaimStore(Protocol):
    """Keeps fallback query cost claims by code."""

    def find(self, code: str) -> FallbackQueryCostClaim | None: ...

    def save(self, item: FallbackQueryCostClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQueryCostClaim]: ...


@dataclass
class MemoryFallbackQueryCostClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQueryCostClaim]
    order: list[str]

    def find(self, code: str) -> FallbackQueryCostClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQueryCostClaim) -> None:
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

    def list(self) -> list[FallbackQueryCostClaim]:
        out: list[FallbackQueryCostClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_query_cost_claim_store() -> FallbackQueryCostClaimStore:
    return MemoryFallbackQueryCostClaimStore(items={}, order=[])


@dataclass
class CachedFallbackQueryCostClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQueryCostClaimStore
    entries: dict[str, FallbackQueryCostClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQueryCostClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQueryCostClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQueryCostClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQueryCostClaim]:
        return self.inner.list()


def new_cached_fallback_query_cost_claim_store(
    inner: MemoryFallbackQueryCostClaimStore,
    ttl: int,
    clock: Clock,
) -> FallbackQueryCostClaimStore:
    return CachedFallbackQueryCostClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQueryCostClaimQuery:
    """Selects fallback query cost claims. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQueryCostClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQueryCostClaim]) -> list[FallbackQueryCostClaim]:
        matched: list[FallbackQueryCostClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_query_cost_claims(
    store: FallbackQueryCostClaimStore,
    query: FallbackQueryCostClaimQuery,
) -> list[FallbackQueryCostClaim]:
    return query.apply(store.list())


@dataclass
class FallbackQueryCostClaimView:
    """How screens and exports show a fallback query cost claim."""

    code: str
    title: str
    cost: str
    ceiling: str
    amount: str
    accuracy_text: str
    maximum: str
    status_label: str


def to_fallback_query_cost_claim_view(item: FallbackQueryCostClaim) -> FallbackQueryCostClaimView:
    return FallbackQueryCostClaimView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 40),
        cost=format(item.cost, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        amount=format(item.amount, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_query_cost_claim_views(items: list[FallbackQueryCostClaim]) -> list[FallbackQueryCostClaimView]:
    views: list[FallbackQueryCostClaimView] = []
    for item in items:
        views.append(to_fallback_query_cost_claim_view(item))
    return views


def sum_fallback_query_cost_claim_view(view: FallbackQueryCostClaimView) -> float:
    parsed_cost = float(view.cost)
    parsed_ceiling = float(view.ceiling)
    parsed_amount = float(view.amount)
    return parsed_cost + parsed_ceiling + parsed_amount


@dataclass
class FallbackQueryCostClaimManager:
    """Moves fallback query cost claims through their life cycle and keeps a journal of what it did."""

    store: FallbackQueryCostClaimStore
    validator: FallbackQueryCostClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackQueryCostClaimStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackQueryCostClaimStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_query_cost_claim_manager(
    store: FallbackQueryCostClaimStore,
    clock: Clock,
) -> FallbackQueryCostClaimManager:
    return FallbackQueryCostClaimManager(
        store=store,
        validator=default_fallback_query_cost_claim_validator(),
        clock=clock,
        journal=[],
    )


def merge_fallback_query_cost_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_fallback_query_cost_claim(score: float) -> str:
    """Names the band a fallback query cost claim score falls in."""
    if score < 10.3:
        return "critical"
    if score < 21.5:
        return "low"
    if score < 46.3:
        return "elevated"
    if score < 74.1:
        return "ok"
    return "watch"


def fallback_query_cost_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def fallback_query_cost_claim_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
