"""Tiered export baselines: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class TieredExportBaselineStatus(StrEnum):
    """Where a tiered export baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredExportBaseline:
    """A tiered export baseline as the export team keeps it."""

    code: str
    name: str
    feature_name: str
    expires_at: int
    quantity: int
    schema_version: int
    checksum: str
    status: TieredExportBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExportBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredExportBaselineStatus) -> bool:
        match self.status:
            case TieredExportBaselineStatus.DRAFT:
                return next_ == TieredExportBaselineStatus.ACTIVE or next_ == TieredExportBaselineStatus.SUSPENDED
            case TieredExportBaselineStatus.PENDING:
                match next_:
                    case TieredExportBaselineStatus.ACTIVE | TieredExportBaselineStatus.SUSPENDED:
                        return True
                return False
            case TieredExportBaselineStatus.ACTIVE:
                match next_:
                    case TieredExportBaselineStatus.SUSPENDED | TieredExportBaselineStatus.CLOSED:
                        return True
                return False
            case TieredExportBaselineStatus.SUSPENDED:
                match next_:
                    case TieredExportBaselineStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredExportBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered export baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(float(self.schema_version) - float(self.quantity), 2)

    def copy(self) -> TieredExportBaseline:
        return TieredExportBaseline(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            expires_at=self.expires_at,
            quantity=self.quantity,
            schema_version=self.schema_version,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_export_baseline(code: str, name: str) -> TieredExportBaseline:
    """Starts a tiered export baseline in status draft."""
    return TieredExportBaseline(
        code=code,
        name=name,
        feature_name="",
        expires_at=0,
        quantity=0,
        schema_version=0,
        checksum="",
        status=TieredExportBaselineStatus.DRAFT,
    )


class TieredExportBaselineRule(Protocol):
    """A rule a tiered export baseline must pass. Check returns its problems, or none."""

    def check(self, item: TieredExportBaseline) -> list[str]: ...


@dataclass
class TieredExportBaselineChecksumLengthRule:
    max_length: int

    def check(self, item: TieredExportBaseline) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExportBaselineFeatureNameLengthRule:
    max_length: int

    def check(self, item: TieredExportBaseline) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExportBaselineCodePrefixRule:
    prefix: str

    def check(self, item: TieredExportBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredExportBaselineSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: TieredExportBaseline) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class TieredExportBaselineRequiredChecksumRule:
    message: str

    def check(self, item: TieredExportBaseline) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExportBaselineRequiredFeatureNameRule:
    message: str

    def check(self, item: TieredExportBaseline) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExportBaselineValidator:
    """Runs every rule of a tiered export baseline."""

    rules: list[TieredExportBaselineRule]

    def validate(self, item: TieredExportBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredExportBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredExportBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_export_baseline_validator() -> TieredExportBaselineValidator:
    return TieredExportBaselineValidator(
        rules=[TieredExportBaselineChecksumLengthRule(max_length=255), TieredExportBaselineFeatureNameLengthRule(max_length=32), TieredExportBaselineCodePrefixRule(prefix="ACM"), TieredExportBaselineSchemaVersionRangeRule(min=80, max=1000), TieredExportBaselineRequiredChecksumRule(message="tiered export baseline needs an entry"), TieredExportBaselineRequiredFeatureNameRule(message="tiered export baseline needs a value")],
    )


class TieredExportBaselineStore(Protocol):
    """Keeps tiered export baselines by code."""

    def find(self, code: str) -> TieredExportBaseline | None: ...

    def save(self, item: TieredExportBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExportBaseline]: ...


@dataclass
class MemoryTieredExportBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExportBaseline]
    order: list[str]

    def find(self, code: str) -> TieredExportBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExportBaseline) -> None:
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

    def list(self) -> list[TieredExportBaseline]:
        out: list[TieredExportBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_export_baseline_store() -> TieredExportBaselineStore:
    return MemoryTieredExportBaselineStore(items={}, order=[])


@dataclass
class CachedTieredExportBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExportBaselineStore
    entries: dict[str, TieredExportBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExportBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExportBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExportBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExportBaseline]:
        return self.inner.list()


def new_cached_tiered_export_baseline_store(
    inner: MemoryTieredExportBaselineStore,
    ttl: int,
    clock: Clock,
) -> TieredExportBaselineStore:
    return CachedTieredExportBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExportBaselineQuery:
    """Selects tiered export baselines. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExportBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExportBaseline]) -> list[TieredExportBaseline]:
        matched: list[TieredExportBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_export_baselines(
    store: TieredExportBaselineStore,
    query: TieredExportBaselineQuery,
) -> list[TieredExportBaseline]:
    return query.apply(store.list())


def classify_tiered_export_baseline(score: float) -> str:
    """Names the band a tiered export baseline score falls in."""
    if score < 27.1:
        return "elevated"
    if score < 55.1:
        return "high"
    return "ok"


def tiered_export_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_tiered_export_baseline_code(code: str) -> str:
    """Puts a tiered export baseline code in its canonical TEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TEB-"):
        return clean
    return f"TEB-{clean.replace(' ', '-')}"
