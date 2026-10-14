"""Profile batches: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileBatchStatus(StrEnum):
    """Where a profile batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ProfileBatch:
    """The record of a profile batch and its current status."""

    code: str
    title: str
    external_ref: str
    window_days: int
    row_count: int
    status: ProfileBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ProfileBatchStatus) -> bool:
        match self.status:
            case ProfileBatchStatus.DRAFT:
                return next_ == ProfileBatchStatus.ACTIVE
            case ProfileBatchStatus.PENDING:
                match next_:
                    case ProfileBatchStatus.ACTIVE | ProfileBatchStatus.CLOSED:
                        return True
                return False
            case ProfileBatchStatus.ACTIVE:
                match next_:
                    case ProfileBatchStatus.SUSPENDED:
                        return True
                return False
            case ProfileBatchStatus.SUSPENDED:
                match next_:
                    case ProfileBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(float(self.window_days) * float(self.row_count), 2)

    def copy(self) -> ProfileBatch:
        return ProfileBatch(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            window_days=self.window_days,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_batch(code: str, title: str) -> ProfileBatch:
    """Starts a profile batch in status draft."""
    return ProfileBatch(
        code=code,
        title=title,
        external_ref="",
        window_days=0,
        row_count=0,
        status=ProfileBatchStatus.DRAFT,
    )


class ProfileBatchRule(Protocol):
    """A rule a profile batch must pass. Check returns its problems, or none."""

    def check(self, item: ProfileBatch) -> list[str]: ...


@dataclass
class ProfileBatchRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ProfileBatch) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ProfileBatchCodeLengthRule:
    max_length: int

    def check(self, item: ProfileBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileBatchRequiredCodeRule:
    message: str

    def check(self, item: ProfileBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileBatchRequiredTitleRule:
    message: str

    def check(self, item: ProfileBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileBatchValidator:
    """Runs every rule of a profile batch."""

    rules: list[ProfileBatchRule]

    def validate(self, item: ProfileBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_batch_validator() -> ProfileBatchValidator:
    return ProfileBatchValidator(
        rules=[ProfileBatchRowCountRangeRule(min=1000, max=86400), ProfileBatchCodeLengthRule(max_length=255), ProfileBatchRequiredCodeRule(message="profile batch needs an entry"), ProfileBatchRequiredTitleRule(message="profile batch needs this field")],
    )


class ProfileBatchStore(Protocol):
    """Keeps profile batches by code."""

    def find(self, code: str) -> ProfileBatch | None: ...

    def save(self, item: ProfileBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileBatch]: ...


@dataclass
class MemoryProfileBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileBatch]
    order: list[str]

    def find(self, code: str) -> ProfileBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileBatch) -> None:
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

    def list(self) -> list[ProfileBatch]:
        out: list[ProfileBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_batch_store() -> ProfileBatchStore:
    return MemoryProfileBatchStore(items={}, order=[])


@dataclass
class CachedProfileBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileBatchStore
    entries: dict[str, ProfileBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileBatch]:
        return self.inner.list()


def new_cached_profile_batch_store(inner: MemoryProfileBatchStore, ttl: int, clock: Clock) -> ProfileBatchStore:
    return CachedProfileBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileBatchQuery:
    """Selects profile batches. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileBatch]) -> list[ProfileBatch]:
        matched: list[ProfileBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_batches(store: ProfileBatchStore, query: ProfileBatchQuery) -> list[ProfileBatch]:
    return query.apply(store.list())


@dataclass
class ProfileBatchReport:
    """Totals of profile batches by title."""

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


def build_profile_batch_report(title: str, items: list[ProfileBatch], clock: Clock) -> ProfileBatchReport:
    groups: dict[str, list[ProfileBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ProfileBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ProfileBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_profile_batch(score: float) -> str:
    """Names the band a profile batch score falls in."""
    if score < 13.9:
        return "low"
    if score < 23.9:
        return "watch"
    if score < 53.4:
        return "medium"
    if score < 83.2:
        return "elevated"
    return "ok"


def probe_profile_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def profile_batch_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
