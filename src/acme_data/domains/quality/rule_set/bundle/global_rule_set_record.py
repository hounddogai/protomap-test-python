"""Global rule set records: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GlobalRuleSetRecordStatus(StrEnum):
    """Where a global rule set record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalRuleSetRecord:
    """A global rule set record. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    version: int
    sample_rate: float
    starts_at: int
    status: GlobalRuleSetRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRuleSetRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalRuleSetRecordStatus) -> bool:
        match self.status:
            case GlobalRuleSetRecordStatus.IDLE:
                match next_:
                    case GlobalRuleSetRecordStatus.READY:
                        return True
                return False
            case GlobalRuleSetRecordStatus.WARMING:
                match next_:
                    case GlobalRuleSetRecordStatus.READY | GlobalRuleSetRecordStatus.STOPPED:
                        return True
                return False
            case GlobalRuleSetRecordStatus.READY:
                match next_:
                    case GlobalRuleSetRecordStatus.DRAINING | GlobalRuleSetRecordStatus.STOPPED:
                        return True
                return False
            case GlobalRuleSetRecordStatus.DRAINING:
                return next_ == GlobalRuleSetRecordStatus.STOPPED
        return False

    def move_to(self, next_: GlobalRuleSetRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rule set record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(self.sample_rate * float(self.starts_at), 2)

    def copy(self) -> GlobalRuleSetRecord:
        return GlobalRuleSetRecord(
            code=self.code,
            name=self.name,
            partition=self.partition,
            version=self.version,
            sample_rate=self.sample_rate,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_rule_set_record(code: str, name: str) -> GlobalRuleSetRecord:
    """Starts a global rule set record in status idle."""
    return GlobalRuleSetRecord(
        code=code,
        name=name,
        partition="",
        version=0,
        sample_rate=0.0,
        starts_at=0,
        status=GlobalRuleSetRecordStatus.IDLE,
    )


class GlobalRuleSetRecordRule(Protocol):
    """A rule a global rule set record must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRuleSetRecord) -> list[str]: ...


@dataclass
class GlobalRuleSetRecordNameLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetRecordRequiredCodeRule:
    message: str

    def check(self, item: GlobalRuleSetRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRuleSetRecordCodeLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetRecordCodePrefixRule:
    prefix: str

    def check(self, item: GlobalRuleSetRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalRuleSetRecordRequiredPartitionRule:
    message: str

    def check(self, item: GlobalRuleSetRecord) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRuleSetRecordValidator:
    """Runs every rule of a global rule set record."""

    rules: list[GlobalRuleSetRecordRule]

    def validate(self, item: GlobalRuleSetRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalRuleSetRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRuleSetRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rule_set_record_validator() -> GlobalRuleSetRecordValidator:
    return GlobalRuleSetRecordValidator(
        rules=[GlobalRuleSetRecordNameLengthRule(max_length=120), GlobalRuleSetRecordRequiredCodeRule(message="global rule set record needs an entry"), GlobalRuleSetRecordCodeLengthRule(max_length=255), GlobalRuleSetRecordCodePrefixRule(prefix="X"), GlobalRuleSetRecordRequiredPartitionRule(message="global rule set record needs an entry")],
    )


class GlobalRuleSetRecordStore(Protocol):
    """Keeps global rule set records by code."""

    def find(self, code: str) -> GlobalRuleSetRecord | None: ...

    def save(self, item: GlobalRuleSetRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalRuleSetRecord]: ...


@dataclass
class MemoryGlobalRuleSetRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalRuleSetRecord]
    order: list[str]

    def find(self, code: str) -> GlobalRuleSetRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalRuleSetRecord) -> None:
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

    def list(self) -> list[GlobalRuleSetRecord]:
        out: list[GlobalRuleSetRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_rule_set_record_store() -> GlobalRuleSetRecordStore:
    return MemoryGlobalRuleSetRecordStore(items={}, order=[])


@dataclass
class CachedGlobalRuleSetRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalRuleSetRecordStore
    entries: dict[str, GlobalRuleSetRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalRuleSetRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalRuleSetRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalRuleSetRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalRuleSetRecord]:
        return self.inner.list()


def new_cached_global_rule_set_record_store(
    inner: MemoryGlobalRuleSetRecordStore,
    ttl: int,
    clock: Clock,
) -> GlobalRuleSetRecordStore:
    return CachedGlobalRuleSetRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalRuleSetRecordQuery:
    """Selects global rule set records. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalRuleSetRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalRuleSetRecord]) -> list[GlobalRuleSetRecord]:
        matched: list[GlobalRuleSetRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_rule_set_records(
    store: GlobalRuleSetRecordStore,
    query: GlobalRuleSetRecordQuery,
) -> list[GlobalRuleSetRecord]:
    return query.apply(store.list())


@dataclass
class GlobalRuleSetRecordView:
    """How screens and exports show a global rule set record."""

    code: str
    name_text: str
    partition_text: str
    version_text: str
    sample_rate_text: str
    starts_at: str
    status_label: str


def to_global_rule_set_record_view(item: GlobalRuleSetRecord) -> GlobalRuleSetRecordView:
    return GlobalRuleSetRecordView(
        code=truncate(item.code, 64),
        name_text=item.name,
        partition_text=truncate(item.partition, 120),
        version_text=str(item.version),
        sample_rate_text=format(item.sample_rate, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_rule_set_record_views(items: list[GlobalRuleSetRecord]) -> list[GlobalRuleSetRecordView]:
    views: list[GlobalRuleSetRecordView] = []
    for item in items:
        views.append(to_global_rule_set_record_view(item))
    return views


def sum_global_rule_set_record_view(view: GlobalRuleSetRecordView) -> float:
    parsed_version = int(view.version_text)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_version) + parsed_sample_rate + float(parsed_starts_at)


def merge_global_rule_set_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_rule_set_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91817.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91817.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_rule_set_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
