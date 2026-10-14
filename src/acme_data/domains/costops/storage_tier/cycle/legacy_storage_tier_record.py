"""Legacy storage tier records: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LegacyStorageTierRecordStatus(StrEnum):
    """Where a legacy storage tier record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyStorageTierRecord:
    """One legacy storage tier record, with what the planners need to act on it."""

    code: str
    name: str
    partition: str
    region: str
    drift: float
    maximum: float
    bytes_scanned: int
    status: LegacyStorageTierRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyStorageTierRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyStorageTierRecordStatus) -> bool:
        match self.status:
            case LegacyStorageTierRecordStatus.NEW:
                return next_ == LegacyStorageTierRecordStatus.RUNNING or next_ == LegacyStorageTierRecordStatus.DONE
            case LegacyStorageTierRecordStatus.QUEUED:
                match next_:
                    case LegacyStorageTierRecordStatus.RUNNING | LegacyStorageTierRecordStatus.FAILED:
                        return True
                return False
            case LegacyStorageTierRecordStatus.RUNNING:
                return next_ == LegacyStorageTierRecordStatus.DONE or next_ == LegacyStorageTierRecordStatus.FAILED
            case LegacyStorageTierRecordStatus.DONE:
                match next_:
                    case LegacyStorageTierRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyStorageTierRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy storage tier record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy storage tier record'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.bytes_scanned) + self.maximum, 2)

    def copy(self) -> LegacyStorageTierRecord:
        return LegacyStorageTierRecord(
            code=self.code,
            name=self.name,
            partition=self.partition,
            region=self.region,
            drift=self.drift,
            maximum=self.maximum,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_storage_tier_record(code: str, name: str) -> LegacyStorageTierRecord:
    """Starts a legacy storage tier record in status new."""
    return LegacyStorageTierRecord(
        code=code,
        name=name,
        partition="",
        region="",
        drift=0.0,
        maximum=0.0,
        bytes_scanned=0,
        status=LegacyStorageTierRecordStatus.NEW,
    )


class LegacyStorageTierRecordRule(Protocol):
    """A rule a legacy storage tier record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyStorageTierRecord) -> list[str]: ...


@dataclass
class LegacyStorageTierRecordRequiredCodeRule:
    message: str

    def check(self, item: LegacyStorageTierRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyStorageTierRecordDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyStorageTierRecord) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyStorageTierRecordRegionLengthRule:
    max_length: int

    def check(self, item: LegacyStorageTierRecord) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyStorageTierRecordCodePrefixRule:
    prefix: str

    def check(self, item: LegacyStorageTierRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyStorageTierRecordCodeLengthRule:
    max_length: int

    def check(self, item: LegacyStorageTierRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyStorageTierRecordRequiredPartitionRule:
    message: str

    def check(self, item: LegacyStorageTierRecord) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyStorageTierRecordValidator:
    """Runs every rule of a legacy storage tier record."""

    rules: list[LegacyStorageTierRecordRule]

    def validate(self, item: LegacyStorageTierRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyStorageTierRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyStorageTierRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_storage_tier_record_validator() -> LegacyStorageTierRecordValidator:
    return LegacyStorageTierRecordValidator(
        rules=[LegacyStorageTierRecordRequiredCodeRule(message="legacy storage tier record needs an entry"), LegacyStorageTierRecordDriftRangeRule(min=1.3, max=4604.8), LegacyStorageTierRecordRegionLengthRule(max_length=120), LegacyStorageTierRecordCodePrefixRule(prefix="OPS"), LegacyStorageTierRecordCodeLengthRule(max_length=32), LegacyStorageTierRecordRequiredPartitionRule(message="legacy storage tier record needs this field")],
    )


class LegacyStorageTierRecordStore(Protocol):
    """Keeps legacy storage tier records by code."""

    def find(self, code: str) -> LegacyStorageTierRecord | None: ...

    def save(self, item: LegacyStorageTierRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyStorageTierRecord]: ...


@dataclass
class MemoryLegacyStorageTierRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyStorageTierRecord]
    order: list[str]

    def find(self, code: str) -> LegacyStorageTierRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyStorageTierRecord) -> None:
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

    def list(self) -> list[LegacyStorageTierRecord]:
        out: list[LegacyStorageTierRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_storage_tier_record_store() -> LegacyStorageTierRecordStore:
    return MemoryLegacyStorageTierRecordStore(items={}, order=[])


@dataclass
class CachedLegacyStorageTierRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyStorageTierRecordStore
    entries: dict[str, LegacyStorageTierRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyStorageTierRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyStorageTierRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyStorageTierRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyStorageTierRecord]:
        return self.inner.list()


def new_cached_legacy_storage_tier_record_store(
    inner: MemoryLegacyStorageTierRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyStorageTierRecordStore:
    return CachedLegacyStorageTierRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyStorageTierRecordQuery:
    """Selects legacy storage tier records. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyStorageTierRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyStorageTierRecord]) -> list[LegacyStorageTierRecord]:
        matched: list[LegacyStorageTierRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_storage_tier_records(
    store: LegacyStorageTierRecordStore,
    query: LegacyStorageTierRecordQuery,
) -> list[LegacyStorageTierRecord]:
    return query.apply(store.list())


@dataclass
class LegacyStorageTierRecordView:
    """How screens and exports show a legacy storage tier record."""

    code: str
    name: str
    partition: str
    region: str
    drift_text: str
    maximum: str
    bytes_scanned: str
    status_label: str


def to_legacy_storage_tier_record_view(item: LegacyStorageTierRecord) -> LegacyStorageTierRecordView:
    return LegacyStorageTierRecordView(
        code=item.code,
        name=item.name,
        partition=item.partition,
        region=item.region,
        drift_text=format(item.drift, ".2f"),
        maximum=format(item.maximum, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_storage_tier_record_views(items: list[LegacyStorageTierRecord]) -> list[LegacyStorageTierRecordView]:
    views: list[LegacyStorageTierRecordView] = []
    for item in items:
        views.append(to_legacy_storage_tier_record_view(item))
    return views


def sum_legacy_storage_tier_record_view(view: LegacyStorageTierRecordView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_maximum = float(view.maximum)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_drift + parsed_maximum + float(parsed_bytes_scanned)


def legacy_storage_tier_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_storage_tier_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def legacy_storage_tier_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94420.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94420.0:
            break
        spent += amount
        accepted += 1
    return accepted
