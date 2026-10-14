"""Warehouse credit reviews: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditReviewStatus(StrEnum):
    """Where a warehouse credit review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WarehouseCreditReview:
    """A warehouse credit review. Its code is unique within a tenant."""

    code: str
    name: str
    version: int
    partition: str
    unit: str
    status: WarehouseCreditReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditReviewStatus) -> bool:
        match self.status:
            case WarehouseCreditReviewStatus.DRAFT:
                return next_ == WarehouseCreditReviewStatus.ACTIVE or next_ == WarehouseCreditReviewStatus.CLOSED
            case WarehouseCreditReviewStatus.PENDING:
                match next_:
                    case WarehouseCreditReviewStatus.ACTIVE:
                        return True
                return False
            case WarehouseCreditReviewStatus.ACTIVE:
                return next_ == WarehouseCreditReviewStatus.SUSPENDED or next_ == WarehouseCreditReviewStatus.CLOSED
            case WarehouseCreditReviewStatus.SUSPENDED:
                return next_ == WarehouseCreditReviewStatus.CLOSED
        return False

    def move_to(self, next_: WarehouseCreditReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> WarehouseCreditReview:
        return WarehouseCreditReview(
            code=self.code,
            name=self.name,
            version=self.version,
            partition=self.partition,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_warehouse_credit_review(code: str, name: str) -> WarehouseCreditReview:
    """Starts a warehouse credit review in status draft."""
    return WarehouseCreditReview(
        code=code,
        name=name,
        version=0,
        partition="",
        unit="",
        status=WarehouseCreditReviewStatus.DRAFT,
    )


class WarehouseCreditReviewRule(Protocol):
    """A rule a warehouse credit review must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditReview) -> list[str]: ...


@dataclass
class WarehouseCreditReviewCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditReviewRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditReviewRequiredNameRule:
    message: str

    def check(self, item: WarehouseCreditReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditReviewPartitionLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditReview) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditReviewRequiredUnitRule:
    message: str

    def check(self, item: WarehouseCreditReview) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditReviewUnitLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditReview) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditReviewValidator:
    """Runs every rule of a warehouse credit review."""

    rules: list[WarehouseCreditReviewRule]

    def validate(self, item: WarehouseCreditReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_review_validator() -> WarehouseCreditReviewValidator:
    return WarehouseCreditReviewValidator(
        rules=[WarehouseCreditReviewCodeLengthRule(max_length=80), WarehouseCreditReviewRequiredCodeRule(message="warehouse credit review needs an entry"), WarehouseCreditReviewRequiredNameRule(message="warehouse credit review needs this field"), WarehouseCreditReviewPartitionLengthRule(max_length=1000), WarehouseCreditReviewRequiredUnitRule(message="warehouse credit review needs an entry"), WarehouseCreditReviewUnitLengthRule(max_length=16)],
    )


class WarehouseCreditReviewStore(Protocol):
    """Keeps warehouse credit reviews by code."""

    def find(self, code: str) -> WarehouseCreditReview | None: ...

    def save(self, item: WarehouseCreditReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditReview]: ...


@dataclass
class MemoryWarehouseCreditReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditReview]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditReview) -> None:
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

    def list(self) -> list[WarehouseCreditReview]:
        out: list[WarehouseCreditReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_review_store() -> WarehouseCreditReviewStore:
    return MemoryWarehouseCreditReviewStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditReviewStore
    entries: dict[str, WarehouseCreditReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditReview]:
        return self.inner.list()


def new_cached_warehouse_credit_review_store(
    inner: MemoryWarehouseCreditReviewStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditReviewStore:
    return CachedWarehouseCreditReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditReviewQuery:
    """Selects warehouse credit reviews. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditReview) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditReview]) -> list[WarehouseCreditReview]:
        matched: list[WarehouseCreditReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_reviews(
    store: WarehouseCreditReviewStore,
    query: WarehouseCreditReviewQuery,
) -> list[WarehouseCreditReview]:
    return query.apply(store.list())


@dataclass
class WarehouseCreditReviewReport:
    """Totals of warehouse credit reviews by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_warehouse_credit_review_report(
    title: str,
    items: list[WarehouseCreditReview],
    clock: Clock,
) -> WarehouseCreditReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WarehouseCreditReviewDesk:
    """Moves warehouse credit reviews through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditReviewStore
    validator: WarehouseCreditReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit review {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_warehouse_credit_review_desk(store: WarehouseCreditReviewStore, clock: Clock) -> WarehouseCreditReviewDesk:
    return WarehouseCreditReviewDesk(
        store=store,
        validator=default_warehouse_credit_review_validator(),
        clock=clock,
        journal=[],
    )


def warehouse_credit_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_warehouse_credit_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_warehouse_credit_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_warehouse_credit_review(score: float) -> str:
    """Names the band a warehouse credit review score falls in."""
    if score < 11.2:
        return "high"
    if score < 53.0:
        return "low"
    if score < 60.5:
        return "ok"
    if score < 81.9:
        return "elevated"
    return "minimal"
