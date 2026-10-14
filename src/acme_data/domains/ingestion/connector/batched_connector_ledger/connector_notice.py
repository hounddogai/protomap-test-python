"""Connector notices: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ConnectorNoticeStatus(StrEnum):
    """Where a connector notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorNotice:
    """A connector notice. Its code is unique within a tenant."""

    code: str
    label: str
    null_ratio: float
    starts_at: int
    created_at: int
    segment: str
    row_count: int
    owner_team: str
    status: ConnectorNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorNoticeStatus) -> bool:
        match self.status:
            case ConnectorNoticeStatus.NEW:
                return next_ == ConnectorNoticeStatus.DONE or next_ == ConnectorNoticeStatus.FAILED
            case ConnectorNoticeStatus.QUEUED:
                match next_:
                    case ConnectorNoticeStatus.DONE | ConnectorNoticeStatus.FAILED:
                        return True
                return False
            case ConnectorNoticeStatus.RUNNING:
                match next_:
                    case ConnectorNoticeStatus.FAILED:
                        return True
                return False
            case ConnectorNoticeStatus.DONE:
                return next_ == ConnectorNoticeStatus.FAILED
        return False

    def move_to(self, next_: ConnectorNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.created_at) * self.null_ratio, 2)

    def copy(self) -> ConnectorNotice:
        return ConnectorNotice(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            starts_at=self.starts_at,
            created_at=self.created_at,
            segment=self.segment,
            row_count=self.row_count,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_connector_notice(code: str, label: str) -> ConnectorNotice:
    """Starts a connector notice in status new."""
    return ConnectorNotice(
        code=code,
        label=label,
        null_ratio=0.0,
        starts_at=0,
        created_at=0,
        segment="",
        row_count=0,
        owner_team="",
        status=ConnectorNoticeStatus.NEW,
    )


class ConnectorNoticeRule(Protocol):
    """A rule a connector notice must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorNotice) -> list[str]: ...


@dataclass
class ConnectorNoticeRequiredOwnerTeamRule:
    message: str

    def check(self, item: ConnectorNotice) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorNoticeNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorNotice) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ConnectorNoticeCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorNoticeSegmentLengthRule:
    max_length: int

    def check(self, item: ConnectorNotice) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorNoticeCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorNoticeValidator:
    """Runs every rule of a connector notice."""

    rules: list[ConnectorNoticeRule]

    def validate(self, item: ConnectorNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_notice_validator() -> ConnectorNoticeValidator:
    return ConnectorNoticeValidator(
        rules=[ConnectorNoticeRequiredOwnerTeamRule(message="connector notice needs a value"), ConnectorNoticeNullRatioRangeRule(min=0.9, max=168.3), ConnectorNoticeCodePrefixRule(prefix="Q"), ConnectorNoticeSegmentLengthRule(max_length=255), ConnectorNoticeCodeLengthRule(max_length=32)],
    )


class ConnectorNoticeStore(Protocol):
    """Keeps connector notices by code."""

    def find(self, code: str) -> ConnectorNotice | None: ...

    def save(self, item: ConnectorNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorNotice]: ...


@dataclass
class MemoryConnectorNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorNotice]
    order: list[str]

    def find(self, code: str) -> ConnectorNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorNotice) -> None:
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

    def list(self) -> list[ConnectorNotice]:
        out: list[ConnectorNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_notice_store() -> ConnectorNoticeStore:
    return MemoryConnectorNoticeStore(items={}, order=[])


@dataclass
class CachedConnectorNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorNoticeStore
    entries: dict[str, ConnectorNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorNotice]:
        return self.inner.list()


def new_cached_connector_notice_store(
    inner: MemoryConnectorNoticeStore,
    ttl: int,
    clock: Clock,
) -> ConnectorNoticeStore:
    return CachedConnectorNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorNoticeQuery:
    """Selects connector notices. Empty fields match all."""

    segment: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorNotice) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorNotice]) -> list[ConnectorNotice]:
        matched: list[ConnectorNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_notices(store: ConnectorNoticeStore, query: ConnectorNoticeQuery) -> list[ConnectorNotice]:
    return query.apply(store.list())


@dataclass
class ConnectorNoticeView:
    """How screens and exports show a connector notice."""

    code_text: str
    label: str
    null_ratio: str
    starts_at: str
    created_at: str
    segment: str
    row_count_text: str
    owner_team: str
    status_label: str


def to_connector_notice_view(item: ConnectorNotice) -> ConnectorNoticeView:
    return ConnectorNoticeView(
        code_text=truncate(item.code, 40),
        label=truncate(item.label, 80),
        null_ratio=format(item.null_ratio, ".2f"),
        starts_at=str(item.starts_at),
        created_at=str(item.created_at),
        segment=item.segment,
        row_count_text=str(item.row_count),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_connector_notice_views(items: list[ConnectorNotice]) -> list[ConnectorNoticeView]:
    views: list[ConnectorNoticeView] = []
    for item in items:
        views.append(to_connector_notice_view(item))
    return views


def sum_connector_notice_view(view: ConnectorNoticeView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_starts_at = int(view.starts_at)
    parsed_created_at = int(view.created_at)
    return parsed_null_ratio + float(parsed_starts_at) + float(parsed_created_at)


def normalize_connector_notice_code(code: str) -> str:
    """Puts a connector notice code in its canonical CN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CN-"):
        return clean
    return f"CN-{clean.replace(' ', '-')}"


def connector_notice_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def connector_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
