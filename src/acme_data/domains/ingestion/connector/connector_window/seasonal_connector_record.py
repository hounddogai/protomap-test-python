"""Seasonal connector records: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class SeasonalConnectorRecordStatus(StrEnum):
    """Where a seasonal connector record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalConnectorRecord:
    """One seasonal connector record, with what the planners need to act on it."""

    code: str
    name: str
    maximum: float
    updated_at: int
    title: str
    grace_days: int
    summary: str
    model_id: str
    batch_size: int
    status: SeasonalConnectorRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConnectorRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalConnectorRecordStatus) -> bool:
        match self.status:
            case SeasonalConnectorRecordStatus.PROPOSED:
                match next_:
                    case SeasonalConnectorRecordStatus.APPROVED | SeasonalConnectorRecordStatus.REJECTED:
                        return True
                return False
            case SeasonalConnectorRecordStatus.APPROVED:
                return next_ == SeasonalConnectorRecordStatus.REJECTED or next_ == SeasonalConnectorRecordStatus.WITHDRAWN
            case SeasonalConnectorRecordStatus.REJECTED:
                return next_ == SeasonalConnectorRecordStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalConnectorRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal connector record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(float(self.batch_size) + float(self.updated_at), 2)

    def copy(self) -> SeasonalConnectorRecord:
        return SeasonalConnectorRecord(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            updated_at=self.updated_at,
            title=self.title,
            grace_days=self.grace_days,
            summary=self.summary,
            model_id=self.model_id,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_connector_record(code: str, name: str) -> SeasonalConnectorRecord:
    """Starts a seasonal connector record in status proposed."""
    return SeasonalConnectorRecord(
        code=code,
        name=name,
        maximum=0.0,
        updated_at=0,
        title="",
        grace_days=0,
        summary="",
        model_id="",
        batch_size=0,
        status=SeasonalConnectorRecordStatus.PROPOSED,
    )


class SeasonalConnectorRecordRule(Protocol):
    """A rule a seasonal connector record must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConnectorRecord) -> list[str]: ...


@dataclass
class SeasonalConnectorRecordRequiredTitleRule:
    message: str

    def check(self, item: SeasonalConnectorRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorRecordCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalConnectorRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConnectorRecordRequiredNameRule:
    message: str

    def check(self, item: SeasonalConnectorRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorRecordTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalConnectorRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConnectorRecordUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalConnectorRecord) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalConnectorRecordAllowedTitleRule:
    allowed: list[str]

    def check(self, item: SeasonalConnectorRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class SeasonalConnectorRecordValidator:
    """Runs every rule of a seasonal connector record."""

    rules: list[SeasonalConnectorRecordRule]

    def validate(self, item: SeasonalConnectorRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalConnectorRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConnectorRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_connector_record_validator() -> SeasonalConnectorRecordValidator:
    return SeasonalConnectorRecordValidator(
        rules=[SeasonalConnectorRecordRequiredTitleRule(message="seasonal connector record needs an entry"), SeasonalConnectorRecordCodeLengthRule(max_length=32), SeasonalConnectorRecordRequiredNameRule(message="seasonal connector record needs an entry"), SeasonalConnectorRecordTitleLengthRule(max_length=1000), SeasonalConnectorRecordUpdatedAtRangeRule(min=80, max=255), SeasonalConnectorRecordAllowedTitleRule(allowed=["capped"])],
    )


class SeasonalConnectorRecordStore(Protocol):
    """Keeps seasonal connector records by code."""

    def find(self, code: str) -> SeasonalConnectorRecord | None: ...

    def save(self, item: SeasonalConnectorRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConnectorRecord]: ...


@dataclass
class MemorySeasonalConnectorRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConnectorRecord]
    order: list[str]

    def find(self, code: str) -> SeasonalConnectorRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConnectorRecord) -> None:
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

    def list(self) -> list[SeasonalConnectorRecord]:
        out: list[SeasonalConnectorRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_connector_record_store() -> SeasonalConnectorRecordStore:
    return MemorySeasonalConnectorRecordStore(items={}, order=[])


@dataclass
class CachedSeasonalConnectorRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConnectorRecordStore
    entries: dict[str, SeasonalConnectorRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConnectorRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConnectorRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConnectorRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConnectorRecord]:
        return self.inner.list()


def new_cached_seasonal_connector_record_store(
    inner: MemorySeasonalConnectorRecordStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConnectorRecordStore:
    return CachedSeasonalConnectorRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConnectorRecordQuery:
    """Selects seasonal connector records. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConnectorRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConnectorRecord]) -> list[SeasonalConnectorRecord]:
        matched: list[SeasonalConnectorRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_connector_records(
    store: SeasonalConnectorRecordStore,
    query: SeasonalConnectorRecordQuery,
) -> list[SeasonalConnectorRecord]:
    return query.apply(store.list())


@dataclass
class SeasonalConnectorRecordView:
    """How screens and exports show a seasonal connector record."""

    code: str
    name_text: str
    maximum: str
    updated_at: str
    title: str
    grace_days: str
    summary_text: str
    model_id: str
    batch_size_text: str
    status_label: str


def to_seasonal_connector_record_view(item: SeasonalConnectorRecord) -> SeasonalConnectorRecordView:
    return SeasonalConnectorRecordView(
        code=item.code,
        name_text=item.name,
        maximum=format(item.maximum, ".2f"),
        updated_at=str(item.updated_at),
        title=truncate(item.title, 120),
        grace_days=str(item.grace_days),
        summary_text=item.summary,
        model_id=truncate(item.model_id, 40),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_connector_record_views(items: list[SeasonalConnectorRecord]) -> list[SeasonalConnectorRecordView]:
    views: list[SeasonalConnectorRecordView] = []
    for item in items:
        views.append(to_seasonal_connector_record_view(item))
    return views


def sum_seasonal_connector_record_view(view: SeasonalConnectorRecordView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_updated_at = int(view.updated_at)
    parsed_grace_days = int(view.grace_days)
    return parsed_maximum + float(parsed_updated_at) + float(parsed_grace_days)


def seasonal_connector_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69169.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69169.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_connector_record(score: float) -> str:
    """Names the band a seasonal connector record score falls in."""
    if score < 14.2:
        return "high"
    if score < 17.3:
        return "elevated"
    if score < 26.8:
        return "medium"
    if score < 73.7:
        return "low"
    return "ok"


def seasonal_connector_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
