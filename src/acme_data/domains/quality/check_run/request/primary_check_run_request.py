"""Primary check run requests: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryCheckRunRequestStatus(StrEnum):
    """Where a primary check run request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryCheckRunRequest:
    """One primary check run request, with what the planners need to act on it."""

    code: str
    title: str
    expires_at: int
    duration_minutes: int
    ceiling: float
    watermark: int
    discount: float
    drift: float
    status: PrimaryCheckRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCheckRunRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCheckRunRequestStatus) -> bool:
        match self.status:
            case PrimaryCheckRunRequestStatus.CREATED:
                match next_:
                    case PrimaryCheckRunRequestStatus.VALIDATED | PrimaryCheckRunRequestStatus.PUBLISHED:
                        return True
                return False
            case PrimaryCheckRunRequestStatus.VALIDATED:
                return next_ == PrimaryCheckRunRequestStatus.PUBLISHED or next_ == PrimaryCheckRunRequestStatus.RETIRED
            case PrimaryCheckRunRequestStatus.PUBLISHED:
                return next_ == PrimaryCheckRunRequestStatus.RETIRED
        return False

    def move_to(self, next_: PrimaryCheckRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary check run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'primary check run request'} {self.code}"

    def projected_total(self) -> float:
        return round(self.drift + float(self.duration_minutes), 2)

    def copy(self) -> PrimaryCheckRunRequest:
        return PrimaryCheckRunRequest(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            duration_minutes=self.duration_minutes,
            ceiling=self.ceiling,
            watermark=self.watermark,
            discount=self.discount,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_check_run_request(code: str, title: str) -> PrimaryCheckRunRequest:
    """Starts a primary check run request in status created."""
    return PrimaryCheckRunRequest(
        code=code,
        title=title,
        expires_at=0,
        duration_minutes=0,
        ceiling=0.0,
        watermark=0,
        discount=0.0,
        drift=0.0,
        status=PrimaryCheckRunRequestStatus.CREATED,
    )


class PrimaryCheckRunRequestRule(Protocol):
    """A rule a primary check run request must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCheckRunRequest) -> list[str]: ...


@dataclass
class PrimaryCheckRunRequestWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCheckRunRequest) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCheckRunRequestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCheckRunRequest) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCheckRunRequestRequiredTitleRule:
    message: str

    def check(self, item: PrimaryCheckRunRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCheckRunRequestCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryCheckRunRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCheckRunRequestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PrimaryCheckRunRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class PrimaryCheckRunRequestRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCheckRunRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCheckRunRequestValidator:
    """Runs every rule of a primary check run request."""

    rules: list[PrimaryCheckRunRequestRule]

    def validate(self, item: PrimaryCheckRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryCheckRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCheckRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_check_run_request_validator() -> PrimaryCheckRunRequestValidator:
    return PrimaryCheckRunRequestValidator(
        rules=[PrimaryCheckRunRequestWatermarkRangeRule(min=16, max=86400), PrimaryCheckRunRequestCeilingRangeRule(min=0.1, max=2731.3), PrimaryCheckRunRequestRequiredTitleRule(message="primary check run request needs a value"), PrimaryCheckRunRequestCodeLengthRule(max_length=64), PrimaryCheckRunRequestAllowedTitleRule(allowed=["global", "global", "capped"]), PrimaryCheckRunRequestRequiredCodeRule(message="primary check run request needs an entry")],
    )


class PrimaryCheckRunRequestStore(Protocol):
    """Keeps primary check run requests by code."""

    def find(self, code: str) -> PrimaryCheckRunRequest | None: ...

    def save(self, item: PrimaryCheckRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCheckRunRequest]: ...


@dataclass
class MemoryPrimaryCheckRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCheckRunRequest]
    order: list[str]

    def find(self, code: str) -> PrimaryCheckRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCheckRunRequest) -> None:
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

    def list(self) -> list[PrimaryCheckRunRequest]:
        out: list[PrimaryCheckRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_check_run_request_store() -> PrimaryCheckRunRequestStore:
    return MemoryPrimaryCheckRunRequestStore(items={}, order=[])


@dataclass
class CachedPrimaryCheckRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCheckRunRequestStore
    entries: dict[str, PrimaryCheckRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCheckRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCheckRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCheckRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCheckRunRequest]:
        return self.inner.list()


def new_cached_primary_check_run_request_store(
    inner: MemoryPrimaryCheckRunRequestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCheckRunRequestStore:
    return CachedPrimaryCheckRunRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCheckRunRequestQuery:
    """Selects primary check run requests. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCheckRunRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCheckRunRequest]) -> list[PrimaryCheckRunRequest]:
        matched: list[PrimaryCheckRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_check_run_requests(
    store: PrimaryCheckRunRequestStore,
    query: PrimaryCheckRunRequestQuery,
) -> list[PrimaryCheckRunRequest]:
    return query.apply(store.list())


@dataclass
class PrimaryCheckRunRequestReport:
    """Totals of primary check run requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_check_run_request_report(
    title: str,
    items: list[PrimaryCheckRunRequest],
    clock: Clock,
) -> PrimaryCheckRunRequestReport:
    groups: dict[str, list[PrimaryCheckRunRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryCheckRunRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return PrimaryCheckRunRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_primary_check_run_request(score: float) -> str:
    """Names the band a primary check run request score falls in."""
    if score < 10.4:
        return "elevated"
    if score < 95.7:
        return "watch"
    return "minimal"


def merge_primary_check_run_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_check_run_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
