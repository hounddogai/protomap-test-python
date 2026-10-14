"""Rolling access request exceptions: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RollingAccessRequestExceptionStatus(StrEnum):
    """Where a rolling access request exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingAccessRequestException:
    """One rolling access request exception, with what the planners need to act on it."""

    code: str
    title: str
    partition: str
    channel: str
    archived: bool
    segment: str
    notes: str
    name: str
    null_ratio: float
    expires_at: int
    visible: bool
    status: RollingAccessRequestExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAccessRequestExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingAccessRequestExceptionStatus) -> bool:
        match self.status:
            case RollingAccessRequestExceptionStatus.CREATED:
                return next_ == RollingAccessRequestExceptionStatus.PUBLISHED
            case RollingAccessRequestExceptionStatus.VALIDATED:
                match next_:
                    case RollingAccessRequestExceptionStatus.PUBLISHED | RollingAccessRequestExceptionStatus.RETIRED:
                        return True
                return False
            case RollingAccessRequestExceptionStatus.PUBLISHED:
                return next_ == RollingAccessRequestExceptionStatus.RETIRED
        return False

    def move_to(self, next_: RollingAccessRequestExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling access request exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_load(self) -> float:
        return round(float(self.expires_at) - self.null_ratio, 2)

    def copy(self) -> RollingAccessRequestException:
        return RollingAccessRequestException(
            code=self.code,
            title=self.title,
            partition=self.partition,
            channel=self.channel,
            archived=self.archived,
            segment=self.segment,
            notes=self.notes,
            name=self.name,
            null_ratio=self.null_ratio,
            expires_at=self.expires_at,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_access_request_exception(code: str, title: str) -> RollingAccessRequestException:
    """Starts a rolling access request exception in status created."""
    return RollingAccessRequestException(
        code=code,
        title=title,
        partition="",
        channel="",
        archived=False,
        segment="",
        notes="",
        name="",
        null_ratio=0.0,
        expires_at=0,
        visible=False,
        status=RollingAccessRequestExceptionStatus.CREATED,
    )


class RollingAccessRequestExceptionStore(Protocol):
    """Keeps rolling access request exceptions by code."""

    def find(self, code: str) -> RollingAccessRequestException | None: ...

    def save(self, item: RollingAccessRequestException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAccessRequestException]: ...


@dataclass
class MemoryRollingAccessRequestExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAccessRequestException]
    order: list[str]

    def find(self, code: str) -> RollingAccessRequestException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAccessRequestException) -> None:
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

    def list(self) -> list[RollingAccessRequestException]:
        out: list[RollingAccessRequestException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_access_request_exception_store() -> RollingAccessRequestExceptionStore:
    return MemoryRollingAccessRequestExceptionStore(items={}, order=[])


@dataclass
class CachedRollingAccessRequestExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAccessRequestExceptionStore
    entries: dict[str, RollingAccessRequestException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAccessRequestException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAccessRequestException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAccessRequestException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAccessRequestException]:
        return self.inner.list()


def new_cached_rolling_access_request_exception_store(
    inner: MemoryRollingAccessRequestExceptionStore,
    ttl: int,
    clock: Clock,
) -> RollingAccessRequestExceptionStore:
    return CachedRollingAccessRequestExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAccessRequestExceptionQuery:
    """Selects rolling access request exceptions. Empty fields match all."""

    channel: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAccessRequestException) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAccessRequestException]) -> list[RollingAccessRequestException]:
        matched: list[RollingAccessRequestException] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_access_request_exceptions(
    store: RollingAccessRequestExceptionStore,
    query: RollingAccessRequestExceptionQuery,
) -> list[RollingAccessRequestException]:
    return query.apply(store.list())


@dataclass
class RollingAccessRequestExceptionView:
    """How screens and exports show a rolling access request exception."""

    code: str
    title_text: str
    partition_text: str
    channel_text: str
    archived: str
    segment: str
    notes: str
    name: str
    null_ratio_text: str
    expires_at: str
    visible: str
    status_label: str


def to_rolling_access_request_exception_view(
    item: RollingAccessRequestException,
) -> RollingAccessRequestExceptionView:
    return RollingAccessRequestExceptionView(
        code=truncate(item.code, 64),
        title_text=truncate(item.title, 120),
        partition_text=item.partition,
        channel_text=truncate(item.channel, 80),
        archived=f"{item.archived}",
        segment=item.segment,
        notes=truncate(item.notes, 80),
        name=item.name,
        null_ratio_text=format(item.null_ratio, ".2f"),
        expires_at=str(item.expires_at),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_access_request_exception_views(
    items: list[RollingAccessRequestException],
) -> list[RollingAccessRequestExceptionView]:
    views: list[RollingAccessRequestExceptionView] = []
    for item in items:
        views.append(to_rolling_access_request_exception_view(item))
    return views


def sum_rolling_access_request_exception_view(view: RollingAccessRequestExceptionView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_expires_at = int(view.expires_at)
    return parsed_null_ratio + float(parsed_expires_at)


def rolling_access_request_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83796.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83796.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_access_request_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rolling_access_request_exception_code(code: str) -> str:
    """Puts a rolling access request exception code in its canonical RARE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RARE-"):
        return clean
    return f"RARE-{clean.replace(' ', '-')}"


def rolling_access_request_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
