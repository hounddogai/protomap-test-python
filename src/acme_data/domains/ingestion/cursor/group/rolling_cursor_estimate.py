"""Rolling cursor estimates: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class RollingCursorEstimateStatus(StrEnum):
    """Where a rolling cursor estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingCursorEstimate:
    """A rolling cursor estimate. Its code is unique within a tenant."""

    code: str
    title: str
    floor_value: float
    currency: str
    visible: bool
    partition: str
    row_count: int
    channel: str
    unit: str
    status: RollingCursorEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCursorEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingCursorEstimateStatus) -> bool:
        match self.status:
            case RollingCursorEstimateStatus.NEW:
                return next_ == RollingCursorEstimateStatus.QUEUED or next_ == RollingCursorEstimateStatus.DONE
            case RollingCursorEstimateStatus.QUEUED:
                match next_:
                    case RollingCursorEstimateStatus.FAILED:
                        return True
                return False
            case RollingCursorEstimateStatus.RUNNING:
                match next_:
                    case RollingCursorEstimateStatus.DONE:
                        return True
                return False
            case RollingCursorEstimateStatus.DONE:
                match next_:
                    case RollingCursorEstimateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingCursorEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling cursor estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling cursor estimate'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.floor_value - float(self.row_count), 2)

    def copy(self) -> RollingCursorEstimate:
        return RollingCursorEstimate(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            currency=self.currency,
            visible=self.visible,
            partition=self.partition,
            row_count=self.row_count,
            channel=self.channel,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_cursor_estimate(code: str, title: str) -> RollingCursorEstimate:
    """Starts a rolling cursor estimate in status new."""
    return RollingCursorEstimate(
        code=code,
        title=title,
        floor_value=0.0,
        currency="",
        visible=False,
        partition="",
        row_count=0,
        channel="",
        unit="",
        status=RollingCursorEstimateStatus.NEW,
    )


class RollingCursorEstimateRule(Protocol):
    """A rule a rolling cursor estimate must pass. Check returns its problems, or none."""

    def check(self, item: RollingCursorEstimate) -> list[str]: ...


@dataclass
class RollingCursorEstimatePartitionLengthRule:
    max_length: int

    def check(self, item: RollingCursorEstimate) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCursorEstimateRequiredPartitionRule:
    message: str

    def check(self, item: RollingCursorEstimate) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCursorEstimateVisibleGuardRule:
    limit: float

    def check(self, item: RollingCursorEstimate) -> list[str]:
        if item.visible and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while visible"]
        return []


@dataclass
class RollingCursorEstimateCodePrefixRule:
    prefix: str

    def check(self, item: RollingCursorEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingCursorEstimateCodeLengthRule:
    max_length: int

    def check(self, item: RollingCursorEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCursorEstimateCurrencyLengthRule:
    max_length: int

    def check(self, item: RollingCursorEstimate) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCursorEstimateValidator:
    """Runs every rule of a rolling cursor estimate."""

    rules: list[RollingCursorEstimateRule]

    def validate(self, item: RollingCursorEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingCursorEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCursorEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_cursor_estimate_validator() -> RollingCursorEstimateValidator:
    return RollingCursorEstimateValidator(
        rules=[RollingCursorEstimatePartitionLengthRule(max_length=32), RollingCursorEstimateRequiredPartitionRule(message="rolling cursor estimate needs an entry"), RollingCursorEstimateVisibleGuardRule(limit=9.4), RollingCursorEstimateCodePrefixRule(prefix="X"), RollingCursorEstimateCodeLengthRule(max_length=3600), RollingCursorEstimateCurrencyLengthRule(max_length=80)],
    )


class RollingCursorEstimateStore(Protocol):
    """Keeps rolling cursor estimates by code."""

    def find(self, code: str) -> RollingCursorEstimate | None: ...

    def save(self, item: RollingCursorEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCursorEstimate]: ...


@dataclass
class MemoryRollingCursorEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCursorEstimate]
    order: list[str]

    def find(self, code: str) -> RollingCursorEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCursorEstimate) -> None:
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

    def list(self) -> list[RollingCursorEstimate]:
        out: list[RollingCursorEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_cursor_estimate_store() -> RollingCursorEstimateStore:
    return MemoryRollingCursorEstimateStore(items={}, order=[])


@dataclass
class CachedRollingCursorEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCursorEstimateStore
    entries: dict[str, RollingCursorEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCursorEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCursorEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCursorEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCursorEstimate]:
        return self.inner.list()


def new_cached_rolling_cursor_estimate_store(
    inner: MemoryRollingCursorEstimateStore,
    ttl: int,
    clock: Clock,
) -> RollingCursorEstimateStore:
    return CachedRollingCursorEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCursorEstimateQuery:
    """Selects rolling cursor estimates. Empty fields match all."""

    channel: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCursorEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCursorEstimate]) -> list[RollingCursorEstimate]:
        matched: list[RollingCursorEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_cursor_estimates(
    store: RollingCursorEstimateStore,
    query: RollingCursorEstimateQuery,
) -> list[RollingCursorEstimate]:
    return query.apply(store.list())


def classify_rolling_cursor_estimate(score: float) -> str:
    """Names the band a rolling cursor estimate score falls in."""
    if score < 61.4:
        return "ok"
    if score < 67.5:
        return "medium"
    if score < 75.5:
        return "watch"
    return "elevated"


def merge_rolling_cursor_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
