"""Batched rollback variances: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedRollbackVarianceStatus(StrEnum):
    """Where a batched rollback variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedRollbackVariance:
    """A batched rollback variance. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    locale: str
    cost: float
    currency: str
    discount: float
    status: BatchedRollbackVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRollbackVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedRollbackVarianceStatus) -> bool:
        match self.status:
            case BatchedRollbackVarianceStatus.PROPOSED:
                match next_:
                    case BatchedRollbackVarianceStatus.REJECTED:
                        return True
                return False
            case BatchedRollbackVarianceStatus.APPROVED:
                return next_ == BatchedRollbackVarianceStatus.WITHDRAWN
            case BatchedRollbackVarianceStatus.REJECTED:
                match next_:
                    case BatchedRollbackVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedRollbackVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched rollback variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched rollback variance'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.discount * self.cost, 2)

    def copy(self) -> BatchedRollbackVariance:
        return BatchedRollbackVariance(
            code=self.code,
            name=self.name,
            description=self.description,
            locale=self.locale,
            cost=self.cost,
            currency=self.currency,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_rollback_variance(code: str, name: str) -> BatchedRollbackVariance:
    """Starts a batched rollback variance in status proposed."""
    return BatchedRollbackVariance(
        code=code,
        name=name,
        description="",
        locale="",
        cost=0.0,
        currency="",
        discount=0.0,
        status=BatchedRollbackVarianceStatus.PROPOSED,
    )


class BatchedRollbackVarianceRule(Protocol):
    """A rule a batched rollback variance must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRollbackVariance) -> list[str]: ...


@dataclass
class BatchedRollbackVarianceDiscountRangeRule:
    min: float
    max: float

    def check(self, item: BatchedRollbackVariance) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class BatchedRollbackVarianceRequiredNameRule:
    message: str

    def check(self, item: BatchedRollbackVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRollbackVarianceRequiredDescriptionRule:
    message: str

    def check(self, item: BatchedRollbackVariance) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRollbackVarianceRequiredCodeRule:
    message: str

    def check(self, item: BatchedRollbackVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRollbackVarianceValidator:
    """Runs every rule of a batched rollback variance."""

    rules: list[BatchedRollbackVarianceRule]

    def validate(self, item: BatchedRollbackVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedRollbackVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRollbackVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_rollback_variance_validator() -> BatchedRollbackVarianceValidator:
    return BatchedRollbackVarianceValidator(
        rules=[BatchedRollbackVarianceDiscountRangeRule(min=4.7, max=1778.9), BatchedRollbackVarianceRequiredNameRule(message="batched rollback variance needs a value"), BatchedRollbackVarianceRequiredDescriptionRule(message="batched rollback variance needs an entry"), BatchedRollbackVarianceRequiredCodeRule(message="batched rollback variance needs this field")],
    )


class BatchedRollbackVarianceStore(Protocol):
    """Keeps batched rollback variances by code."""

    def find(self, code: str) -> BatchedRollbackVariance | None: ...

    def save(self, item: BatchedRollbackVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRollbackVariance]: ...


@dataclass
class MemoryBatchedRollbackVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRollbackVariance]
    order: list[str]

    def find(self, code: str) -> BatchedRollbackVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRollbackVariance) -> None:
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

    def list(self) -> list[BatchedRollbackVariance]:
        out: list[BatchedRollbackVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_rollback_variance_store() -> BatchedRollbackVarianceStore:
    return MemoryBatchedRollbackVarianceStore(items={}, order=[])


@dataclass
class CachedBatchedRollbackVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRollbackVarianceStore
    entries: dict[str, BatchedRollbackVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRollbackVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRollbackVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRollbackVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRollbackVariance]:
        return self.inner.list()


def new_cached_batched_rollback_variance_store(
    inner: MemoryBatchedRollbackVarianceStore,
    ttl: int,
    clock: Clock,
) -> BatchedRollbackVarianceStore:
    return CachedBatchedRollbackVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRollbackVarianceQuery:
    """Selects batched rollback variances. Empty fields match all."""

    locale: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRollbackVariance) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRollbackVariance]) -> list[BatchedRollbackVariance]:
        matched: list[BatchedRollbackVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_rollback_variances(
    store: BatchedRollbackVarianceStore,
    query: BatchedRollbackVarianceQuery,
) -> list[BatchedRollbackVariance]:
    return query.apply(store.list())


@dataclass
class BatchedRollbackVarianceView:
    """How screens and exports show a batched rollback variance."""

    code: str
    name: str
    description: str
    locale_text: str
    cost_text: str
    currency: str
    discount_text: str
    status_label: str


def to_batched_rollback_variance_view(item: BatchedRollbackVariance) -> BatchedRollbackVarianceView:
    return BatchedRollbackVarianceView(
        code=item.code,
        name=item.name,
        description=item.description,
        locale_text=item.locale,
        cost_text=format(item.cost, ".2f"),
        currency=item.currency,
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_rollback_variance_views(items: list[BatchedRollbackVariance]) -> list[BatchedRollbackVarianceView]:
    views: list[BatchedRollbackVarianceView] = []
    for item in items:
        views.append(to_batched_rollback_variance_view(item))
    return views


def sum_batched_rollback_variance_view(view: BatchedRollbackVarianceView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_discount = float(view.discount_text)
    return parsed_cost + parsed_discount


@dataclass
class BatchedRollbackVarianceReport:
    """Totals of batched rollback variances by locale."""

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


def build_batched_rollback_variance_report(
    title: str,
    items: list[BatchedRollbackVariance],
    clock: Clock,
) -> BatchedRollbackVarianceReport:
    groups: dict[str, list[BatchedRollbackVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedRollbackVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return BatchedRollbackVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedRollbackVarianceCoordinator:
    """Moves batched rollback variances through their life cycle and keeps a journal of what it did."""

    store: BatchedRollbackVarianceStore
    validator: BatchedRollbackVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched rollback variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedRollbackVarianceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched rollback variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedRollbackVarianceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_batched_rollback_variance_coordinator(
    store: BatchedRollbackVarianceStore,
    clock: Clock,
) -> BatchedRollbackVarianceCoordinator:
    return BatchedRollbackVarianceCoordinator(
        store=store,
        validator=default_batched_rollback_variance_validator(),
        clock=clock,
        journal=[],
    )


def merge_batched_rollback_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_rollback_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def batched_rollback_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78847.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78847.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_batched_rollback_variance_code(code: str) -> str:
    """Puts a batched rollback variance code in its canonical BRV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BRV-"):
        return clean
    return f"BRV-{clean.replace(' ', '-')}"
