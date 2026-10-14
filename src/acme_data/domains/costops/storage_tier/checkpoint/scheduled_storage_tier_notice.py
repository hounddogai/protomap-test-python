"""Scheduled storage tier notices: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ScheduledStorageTierNoticeStatus(StrEnum):
    """Where a scheduled storage tier notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledStorageTierNotice:
    """One scheduled storage tier notice, with what the planners need to act on it."""

    code: str
    title: str
    row_count: int
    archived: bool
    dataset_id: str
    status: ScheduledStorageTierNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledStorageTierNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledStorageTierNoticeStatus) -> bool:
        match self.status:
            case ScheduledStorageTierNoticeStatus.PLANNED:
                return next_ == ScheduledStorageTierNoticeStatus.SCHEDULED or next_ == ScheduledStorageTierNoticeStatus.COMPLETED
            case ScheduledStorageTierNoticeStatus.SCHEDULED:
                match next_:
                    case ScheduledStorageTierNoticeStatus.COMPLETED:
                        return True
                return False
            case ScheduledStorageTierNoticeStatus.IN_PROGRESS:
                return next_ == ScheduledStorageTierNoticeStatus.COMPLETED or next_ == ScheduledStorageTierNoticeStatus.CANCELLED
            case ScheduledStorageTierNoticeStatus.COMPLETED:
                match next_:
                    case ScheduledStorageTierNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledStorageTierNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled storage tier notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled storage tier notice'} {self.code}"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> ScheduledStorageTierNotice:
        return ScheduledStorageTierNotice(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            archived=self.archived,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_storage_tier_notice(code: str, title: str) -> ScheduledStorageTierNotice:
    """Starts a scheduled storage tier notice in status planned."""
    return ScheduledStorageTierNotice(
        code=code,
        title=title,
        row_count=0,
        archived=False,
        dataset_id="",
        status=ScheduledStorageTierNoticeStatus.PLANNED,
    )


class ScheduledStorageTierNoticeRule(Protocol):
    """A rule a scheduled storage tier notice must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledStorageTierNotice) -> list[str]: ...


@dataclass
class ScheduledStorageTierNoticeRequiredTitleRule:
    message: str

    def check(self, item: ScheduledStorageTierNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStorageTierNoticeRequiredDatasetIdRule:
    message: str

    def check(self, item: ScheduledStorageTierNotice) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStorageTierNoticeCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledStorageTierNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStorageTierNoticeCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledStorageTierNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledStorageTierNoticeRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledStorageTierNotice) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledStorageTierNoticeValidator:
    """Runs every rule of a scheduled storage tier notice."""

    rules: list[ScheduledStorageTierNoticeRule]

    def validate(self, item: ScheduledStorageTierNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledStorageTierNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledStorageTierNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_storage_tier_notice_validator() -> ScheduledStorageTierNoticeValidator:
    return ScheduledStorageTierNoticeValidator(
        rules=[ScheduledStorageTierNoticeRequiredTitleRule(message="scheduled storage tier notice needs this field"), ScheduledStorageTierNoticeRequiredDatasetIdRule(message="scheduled storage tier notice needs this field"), ScheduledStorageTierNoticeCodeLengthRule(max_length=80), ScheduledStorageTierNoticeCodePrefixRule(prefix="REF"), ScheduledStorageTierNoticeRowCountRangeRule(min=16, max=32)],
    )


class ScheduledStorageTierNoticeStore(Protocol):
    """Keeps scheduled storage tier notices by code."""

    def find(self, code: str) -> ScheduledStorageTierNotice | None: ...

    def save(self, item: ScheduledStorageTierNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledStorageTierNotice]: ...


@dataclass
class MemoryScheduledStorageTierNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledStorageTierNotice]
    order: list[str]

    def find(self, code: str) -> ScheduledStorageTierNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledStorageTierNotice) -> None:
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

    def list(self) -> list[ScheduledStorageTierNotice]:
        out: list[ScheduledStorageTierNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_storage_tier_notice_store() -> ScheduledStorageTierNoticeStore:
    return MemoryScheduledStorageTierNoticeStore(items={}, order=[])


@dataclass
class CachedScheduledStorageTierNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledStorageTierNoticeStore
    entries: dict[str, ScheduledStorageTierNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledStorageTierNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledStorageTierNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledStorageTierNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledStorageTierNotice]:
        return self.inner.list()


def new_cached_scheduled_storage_tier_notice_store(
    inner: MemoryScheduledStorageTierNoticeStore,
    ttl: int,
    clock: Clock,
) -> ScheduledStorageTierNoticeStore:
    return CachedScheduledStorageTierNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledStorageTierNoticeQuery:
    """Selects scheduled storage tier notices. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledStorageTierNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledStorageTierNotice]) -> list[ScheduledStorageTierNotice]:
        matched: list[ScheduledStorageTierNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_storage_tier_notices(
    store: ScheduledStorageTierNoticeStore,
    query: ScheduledStorageTierNoticeQuery,
) -> list[ScheduledStorageTierNotice]:
    return query.apply(store.list())


def scheduled_storage_tier_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def scheduled_storage_tier_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97953.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97953.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_scheduled_storage_tier_notice_code(code: str) -> str:
    """Puts a scheduled storage tier notice code in its canonical SSTN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSTN-"):
        return clean
    return f"SSTN-{clean.replace(' ', '-')}"


def classify_scheduled_storage_tier_notice(score: float) -> str:
    """Names the band a scheduled storage tier notice score falls in."""
    if score < 2.9:
        return "watch"
    if score < 49.9:
        return "low"
    if score < 97.4:
        return "critical"
    return "elevated"
