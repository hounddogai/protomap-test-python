"""Legacy query plan exceptions: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyQueryPlanExceptionStatus(StrEnum):
    """Where a legacy query plan exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyQueryPlanException:
    """The record of a legacy query plan exception and its current status."""

    code: str
    title: str
    grace_days: int
    summary: str
    schema_version: int
    freshness_hours: int
    capacity: int
    timezone: str
    channel: str
    partition: str
    status: LegacyQueryPlanExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQueryPlanExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyQueryPlanExceptionStatus) -> bool:
        match self.status:
            case LegacyQueryPlanExceptionStatus.REQUESTED:
                match next_:
                    case LegacyQueryPlanExceptionStatus.GRANTED | LegacyQueryPlanExceptionStatus.REVOKED:
                        return True
                return False
            case LegacyQueryPlanExceptionStatus.GRANTED:
                return next_ == LegacyQueryPlanExceptionStatus.REVOKED or next_ == LegacyQueryPlanExceptionStatus.EXPIRED
            case LegacyQueryPlanExceptionStatus.REVOKED:
                match next_:
                    case LegacyQueryPlanExceptionStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyQueryPlanExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy query plan exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(float(self.schema_version) + float(self.capacity), 2)

    def copy(self) -> LegacyQueryPlanException:
        return LegacyQueryPlanException(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            summary=self.summary,
            schema_version=self.schema_version,
            freshness_hours=self.freshness_hours,
            capacity=self.capacity,
            timezone=self.timezone,
            channel=self.channel,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_query_plan_exception(code: str, title: str) -> LegacyQueryPlanException:
    """Starts a legacy query plan exception in status requested."""
    return LegacyQueryPlanException(
        code=code,
        title=title,
        grace_days=0,
        summary="",
        schema_version=0,
        freshness_hours=0,
        capacity=0,
        timezone="",
        channel="",
        partition="",
        status=LegacyQueryPlanExceptionStatus.REQUESTED,
    )


class LegacyQueryPlanExceptionRule(Protocol):
    """A rule a legacy query plan exception must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQueryPlanException) -> list[str]: ...


@dataclass
class LegacyQueryPlanExceptionRequiredTimezoneRule:
    message: str

    def check(self, item: LegacyQueryPlanException) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryPlanExceptionCodeLengthRule:
    max_length: int

    def check(self, item: LegacyQueryPlanException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQueryPlanExceptionSummaryLengthRule:
    max_length: int

    def check(self, item: LegacyQueryPlanException) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQueryPlanExceptionCodePrefixRule:
    prefix: str

    def check(self, item: LegacyQueryPlanException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyQueryPlanExceptionCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQueryPlanException) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class LegacyQueryPlanExceptionValidator:
    """Runs every rule of a legacy query plan exception."""

    rules: list[LegacyQueryPlanExceptionRule]

    def validate(self, item: LegacyQueryPlanException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyQueryPlanException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQueryPlanException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_query_plan_exception_validator() -> LegacyQueryPlanExceptionValidator:
    return LegacyQueryPlanExceptionValidator(
        rules=[LegacyQueryPlanExceptionRequiredTimezoneRule(message="legacy query plan exception needs this field"), LegacyQueryPlanExceptionCodeLengthRule(max_length=3600), LegacyQueryPlanExceptionSummaryLengthRule(max_length=80), LegacyQueryPlanExceptionCodePrefixRule(prefix="ACM"), LegacyQueryPlanExceptionCapacityRangeRule(min=32, max=80)],
    )


class LegacyQueryPlanExceptionStore(Protocol):
    """Keeps legacy query plan exceptions by code."""

    def find(self, code: str) -> LegacyQueryPlanException | None: ...

    def save(self, item: LegacyQueryPlanException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQueryPlanException]: ...


@dataclass
class MemoryLegacyQueryPlanExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQueryPlanException]
    order: list[str]

    def find(self, code: str) -> LegacyQueryPlanException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQueryPlanException) -> None:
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

    def list(self) -> list[LegacyQueryPlanException]:
        out: list[LegacyQueryPlanException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_query_plan_exception_store() -> LegacyQueryPlanExceptionStore:
    return MemoryLegacyQueryPlanExceptionStore(items={}, order=[])


@dataclass
class CachedLegacyQueryPlanExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQueryPlanExceptionStore
    entries: dict[str, LegacyQueryPlanException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQueryPlanException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQueryPlanException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQueryPlanException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQueryPlanException]:
        return self.inner.list()


def new_cached_legacy_query_plan_exception_store(
    inner: MemoryLegacyQueryPlanExceptionStore,
    ttl: int,
    clock: Clock,
) -> LegacyQueryPlanExceptionStore:
    return CachedLegacyQueryPlanExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQueryPlanExceptionQuery:
    """Selects legacy query plan exceptions. Empty fields match all."""

    channel: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQueryPlanException) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQueryPlanException]) -> list[LegacyQueryPlanException]:
        matched: list[LegacyQueryPlanException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_query_plan_exceptions(
    store: LegacyQueryPlanExceptionStore,
    query: LegacyQueryPlanExceptionQuery,
) -> list[LegacyQueryPlanException]:
    return query.apply(store.list())


@dataclass
class LegacyQueryPlanExceptionReport:
    """Totals of legacy query plan exceptions by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_legacy_query_plan_exception_report(
    title: str,
    items: list[LegacyQueryPlanException],
    clock: Clock,
) -> LegacyQueryPlanExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyQueryPlanExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_query_plan_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def legacy_query_plan_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_query_plan_exception(score: float) -> str:
    """Names the band a legacy query plan exception score falls in."""
    if score < 9.0:
        return "critical"
    if score < 40.5:
        return "elevated"
    if score < 66.8:
        return "minimal"
    return "low"


def legacy_query_plan_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
