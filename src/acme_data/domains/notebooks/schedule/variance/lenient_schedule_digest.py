"""Lenient schedule digests: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class LenientScheduleDigestStatus(StrEnum):
    """Where a lenient schedule digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientScheduleDigest:
    """A lenient schedule digest. Its code is unique within a tenant."""

    code: str
    title: str
    watermark: int
    capacity: int
    grace_days: int
    status: LenientScheduleDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientScheduleDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientScheduleDigestStatus) -> bool:
        match self.status:
            case LenientScheduleDigestStatus.NEW:
                return next_ == LenientScheduleDigestStatus.RUNNING or next_ == LenientScheduleDigestStatus.FAILED
            case LenientScheduleDigestStatus.QUEUED:
                match next_:
                    case LenientScheduleDigestStatus.DONE:
                        return True
                return False
            case LenientScheduleDigestStatus.RUNNING:
                match next_:
                    case LenientScheduleDigestStatus.FAILED:
                        return True
                return False
            case LenientScheduleDigestStatus.DONE:
                return next_ == LenientScheduleDigestStatus.FAILED
        return False

    def move_to(self, next_: LenientScheduleDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schedule digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient schedule digest'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.grace_days) * float(self.watermark), 2)

    def copy(self) -> LenientScheduleDigest:
        return LenientScheduleDigest(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            capacity=self.capacity,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_schedule_digest(code: str, title: str) -> LenientScheduleDigest:
    """Starts a lenient schedule digest in status new."""
    return LenientScheduleDigest(
        code=code,
        title=title,
        watermark=0,
        capacity=0,
        grace_days=0,
        status=LenientScheduleDigestStatus.NEW,
    )


class LenientScheduleDigestRule(Protocol):
    """A rule a lenient schedule digest must pass. Check returns its problems, or none."""

    def check(self, item: LenientScheduleDigest) -> list[str]: ...


@dataclass
class LenientScheduleDigestCodeLengthRule:
    max_length: int

    def check(self, item: LenientScheduleDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientScheduleDigestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientScheduleDigest) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class LenientScheduleDigestRequiredTitleRule:
    message: str

    def check(self, item: LenientScheduleDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientScheduleDigestValidator:
    """Runs every rule of a lenient schedule digest."""

    rules: list[LenientScheduleDigestRule]

    def validate(self, item: LenientScheduleDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientScheduleDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientScheduleDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schedule_digest_validator() -> LenientScheduleDigestValidator:
    return LenientScheduleDigestValidator(
        rules=[LenientScheduleDigestCodeLengthRule(max_length=16), LenientScheduleDigestGraceDaysRangeRule(min=64, max=120), LenientScheduleDigestRequiredTitleRule(message="lenient schedule digest needs a value")],
    )


class LenientScheduleDigestStore(Protocol):
    """Keeps lenient schedule digests by code."""

    def find(self, code: str) -> LenientScheduleDigest | None: ...

    def save(self, item: LenientScheduleDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientScheduleDigest]: ...


@dataclass
class MemoryLenientScheduleDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientScheduleDigest]
    order: list[str]

    def find(self, code: str) -> LenientScheduleDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientScheduleDigest) -> None:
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

    def list(self) -> list[LenientScheduleDigest]:
        out: list[LenientScheduleDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_schedule_digest_store() -> LenientScheduleDigestStore:
    return MemoryLenientScheduleDigestStore(items={}, order=[])


@dataclass
class CachedLenientScheduleDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientScheduleDigestStore
    entries: dict[str, LenientScheduleDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientScheduleDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientScheduleDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientScheduleDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientScheduleDigest]:
        return self.inner.list()


def new_cached_lenient_schedule_digest_store(
    inner: MemoryLenientScheduleDigestStore,
    ttl: int,
    clock: Clock,
) -> LenientScheduleDigestStore:
    return CachedLenientScheduleDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientScheduleDigestQuery:
    """Selects lenient schedule digests. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientScheduleDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientScheduleDigest]) -> list[LenientScheduleDigest]:
        matched: list[LenientScheduleDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_schedule_digests(
    store: LenientScheduleDigestStore,
    query: LenientScheduleDigestQuery,
) -> list[LenientScheduleDigest]:
    return query.apply(store.list())


@dataclass
class LenientScheduleDigestView:
    """How screens and exports show a lenient schedule digest."""

    code: str
    title: str
    watermark_text: str
    capacity: str
    grace_days: str
    status_label: str


def to_lenient_schedule_digest_view(item: LenientScheduleDigest) -> LenientScheduleDigestView:
    return LenientScheduleDigestView(
        code=item.code,
        title=truncate(item.title, 40),
        watermark_text=str(item.watermark),
        capacity=str(item.capacity),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_schedule_digest_views(items: list[LenientScheduleDigest]) -> list[LenientScheduleDigestView]:
    views: list[LenientScheduleDigestView] = []
    for item in items:
        views.append(to_lenient_schedule_digest_view(item))
    return views


def sum_lenient_schedule_digest_view(view: LenientScheduleDigestView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_capacity = int(view.capacity)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_watermark) + float(parsed_capacity) + float(parsed_grace_days)


def lenient_schedule_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_schedule_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75528.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75528.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_schedule_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
