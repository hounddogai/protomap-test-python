"""Tiered feature view records: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredFeatureViewRecordStatus(StrEnum):
    """Where a tiered feature view record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredFeatureViewRecord:
    """A tiered feature view record as the feature view team keeps it."""

    code: str
    label: str
    approved: bool
    external_ref: str
    amount: float
    category: str
    description: str
    row_count: int
    status: TieredFeatureViewRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredFeatureViewRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredFeatureViewRecordStatus) -> bool:
        match self.status:
            case TieredFeatureViewRecordStatus.NEW:
                return next_ == TieredFeatureViewRecordStatus.QUEUED or next_ == TieredFeatureViewRecordStatus.FAILED
            case TieredFeatureViewRecordStatus.QUEUED:
                match next_:
                    case TieredFeatureViewRecordStatus.RUNNING | TieredFeatureViewRecordStatus.DONE:
                        return True
                return False
            case TieredFeatureViewRecordStatus.RUNNING:
                return next_ == TieredFeatureViewRecordStatus.FAILED
            case TieredFeatureViewRecordStatus.DONE:
                match next_:
                    case TieredFeatureViewRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredFeatureViewRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered feature view record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_total(self) -> float:
        return round(self.amount + float(self.row_count), 2)

    def copy(self) -> TieredFeatureViewRecord:
        return TieredFeatureViewRecord(
            code=self.code,
            label=self.label,
            approved=self.approved,
            external_ref=self.external_ref,
            amount=self.amount,
            category=self.category,
            description=self.description,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_feature_view_record(code: str, label: str) -> TieredFeatureViewRecord:
    """Starts a tiered feature view record in status new."""
    return TieredFeatureViewRecord(
        code=code,
        label=label,
        approved=False,
        external_ref="",
        amount=0.0,
        category="",
        description="",
        row_count=0,
        status=TieredFeatureViewRecordStatus.NEW,
    )


class TieredFeatureViewRecordRule(Protocol):
    """A rule a tiered feature view record must pass. Check returns its problems, or none."""

    def check(self, item: TieredFeatureViewRecord) -> list[str]: ...


@dataclass
class TieredFeatureViewRecordCodePrefixRule:
    prefix: str

    def check(self, item: TieredFeatureViewRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredFeatureViewRecordRequiredExternalRefRule:
    message: str

    def check(self, item: TieredFeatureViewRecord) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredFeatureViewRecordLabelLengthRule:
    max_length: int

    def check(self, item: TieredFeatureViewRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredFeatureViewRecordCategoryLengthRule:
    max_length: int

    def check(self, item: TieredFeatureViewRecord) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredFeatureViewRecordRequiredCategoryRule:
    message: str

    def check(self, item: TieredFeatureViewRecord) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredFeatureViewRecordRequiredLabelRule:
    message: str

    def check(self, item: TieredFeatureViewRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredFeatureViewRecordValidator:
    """Runs every rule of a tiered feature view record."""

    rules: list[TieredFeatureViewRecordRule]

    def validate(self, item: TieredFeatureViewRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredFeatureViewRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredFeatureViewRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_feature_view_record_validator() -> TieredFeatureViewRecordValidator:
    return TieredFeatureViewRecordValidator(
        rules=[TieredFeatureViewRecordCodePrefixRule(prefix="X"), TieredFeatureViewRecordRequiredExternalRefRule(message="tiered feature view record needs an entry"), TieredFeatureViewRecordLabelLengthRule(max_length=120), TieredFeatureViewRecordCategoryLengthRule(max_length=16), TieredFeatureViewRecordRequiredCategoryRule(message="tiered feature view record needs a value"), TieredFeatureViewRecordRequiredLabelRule(message="tiered feature view record needs an entry")],
    )


class TieredFeatureViewRecordStore(Protocol):
    """Keeps tiered feature view records by code."""

    def find(self, code: str) -> TieredFeatureViewRecord | None: ...

    def save(self, item: TieredFeatureViewRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredFeatureViewRecord]: ...


@dataclass
class MemoryTieredFeatureViewRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredFeatureViewRecord]
    order: list[str]

    def find(self, code: str) -> TieredFeatureViewRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredFeatureViewRecord) -> None:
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

    def list(self) -> list[TieredFeatureViewRecord]:
        out: list[TieredFeatureViewRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_feature_view_record_store() -> TieredFeatureViewRecordStore:
    return MemoryTieredFeatureViewRecordStore(items={}, order=[])


@dataclass
class CachedTieredFeatureViewRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredFeatureViewRecordStore
    entries: dict[str, TieredFeatureViewRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredFeatureViewRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredFeatureViewRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredFeatureViewRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredFeatureViewRecord]:
        return self.inner.list()


def new_cached_tiered_feature_view_record_store(
    inner: MemoryTieredFeatureViewRecordStore,
    ttl: int,
    clock: Clock,
) -> TieredFeatureViewRecordStore:
    return CachedTieredFeatureViewRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredFeatureViewRecordQuery:
    """Selects tiered feature view records. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredFeatureViewRecord) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredFeatureViewRecord]) -> list[TieredFeatureViewRecord]:
        matched: list[TieredFeatureViewRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_feature_view_records(
    store: TieredFeatureViewRecordStore,
    query: TieredFeatureViewRecordQuery,
) -> list[TieredFeatureViewRecord]:
    return query.apply(store.list())


def tiered_feature_view_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def tiered_feature_view_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_feature_view_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1226.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1226.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_tiered_feature_view_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-feature-view-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
