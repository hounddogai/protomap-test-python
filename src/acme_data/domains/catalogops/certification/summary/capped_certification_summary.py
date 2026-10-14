"""Capped certification summaries: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedCertificationSummaryStatus(StrEnum):
    """Where a capped certification summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedCertificationSummary:
    """One capped certification summary, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    attempts: int
    job_id: str
    row_count: int
    visible: bool
    cost: float
    status: CappedCertificationSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCertificationSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedCertificationSummaryStatus) -> bool:
        match self.status:
            case CappedCertificationSummaryStatus.PLANNED:
                return next_ == CappedCertificationSummaryStatus.IN_PROGRESS
            case CappedCertificationSummaryStatus.SCHEDULED:
                return next_ == CappedCertificationSummaryStatus.IN_PROGRESS
            case CappedCertificationSummaryStatus.IN_PROGRESS:
                match next_:
                    case CappedCertificationSummaryStatus.COMPLETED:
                        return True
                return False
            case CappedCertificationSummaryStatus.COMPLETED:
                return next_ == CappedCertificationSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: CappedCertificationSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped certification summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(float(self.quantity) + float(self.attempts), 2)

    def copy(self) -> CappedCertificationSummary:
        return CappedCertificationSummary(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            attempts=self.attempts,
            job_id=self.job_id,
            row_count=self.row_count,
            visible=self.visible,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_certification_summary(code: str, title: str) -> CappedCertificationSummary:
    """Starts a capped certification summary in status planned."""
    return CappedCertificationSummary(
        code=code,
        title=title,
        quantity=0,
        attempts=0,
        job_id="",
        row_count=0,
        visible=False,
        cost=0.0,
        status=CappedCertificationSummaryStatus.PLANNED,
    )


class CappedCertificationSummaryRule(Protocol):
    """A rule a capped certification summary must pass. Check returns its problems, or none."""

    def check(self, item: CappedCertificationSummary) -> list[str]: ...


@dataclass
class CappedCertificationSummaryCodeLengthRule:
    max_length: int

    def check(self, item: CappedCertificationSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCertificationSummaryRequiredCodeRule:
    message: str

    def check(self, item: CappedCertificationSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCertificationSummaryRequiredJobIdRule:
    message: str

    def check(self, item: CappedCertificationSummary) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCertificationSummaryRequiredTitleRule:
    message: str

    def check(self, item: CappedCertificationSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCertificationSummaryCodePrefixRule:
    prefix: str

    def check(self, item: CappedCertificationSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCertificationSummaryQuantityRangeRule:
    min: int
    max: int

    def check(self, item: CappedCertificationSummary) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class CappedCertificationSummaryValidator:
    """Runs every rule of a capped certification summary."""

    rules: list[CappedCertificationSummaryRule]

    def validate(self, item: CappedCertificationSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCertificationSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCertificationSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_certification_summary_validator() -> CappedCertificationSummaryValidator:
    return CappedCertificationSummaryValidator(
        rules=[CappedCertificationSummaryCodeLengthRule(max_length=3600), CappedCertificationSummaryRequiredCodeRule(message="capped certification summary needs this field"), CappedCertificationSummaryRequiredJobIdRule(message="capped certification summary needs a value"), CappedCertificationSummaryRequiredTitleRule(message="capped certification summary needs a value"), CappedCertificationSummaryCodePrefixRule(prefix="Q"), CappedCertificationSummaryQuantityRangeRule(min=120, max=120)],
    )


class CappedCertificationSummaryStore(Protocol):
    """Keeps capped certification summaries by code."""

    def find(self, code: str) -> CappedCertificationSummary | None: ...

    def save(self, item: CappedCertificationSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCertificationSummary]: ...


@dataclass
class MemoryCappedCertificationSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCertificationSummary]
    order: list[str]

    def find(self, code: str) -> CappedCertificationSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCertificationSummary) -> None:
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

    def list(self) -> list[CappedCertificationSummary]:
        out: list[CappedCertificationSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_certification_summary_store() -> CappedCertificationSummaryStore:
    return MemoryCappedCertificationSummaryStore(items={}, order=[])


@dataclass
class CachedCappedCertificationSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCertificationSummaryStore
    entries: dict[str, CappedCertificationSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCertificationSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCertificationSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCertificationSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCertificationSummary]:
        return self.inner.list()


def new_cached_capped_certification_summary_store(
    inner: MemoryCappedCertificationSummaryStore,
    ttl: int,
    clock: Clock,
) -> CappedCertificationSummaryStore:
    return CachedCappedCertificationSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCertificationSummaryQuery:
    """Selects capped certification summaries. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCertificationSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCertificationSummary]) -> list[CappedCertificationSummary]:
        matched: list[CappedCertificationSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_certification_summaries(
    store: CappedCertificationSummaryStore,
    query: CappedCertificationSummaryQuery,
) -> list[CappedCertificationSummary]:
    return query.apply(store.list())


def probe_capped_certification_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-certification-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_certification_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_capped_certification_summary(score: float) -> str:
    """Names the band a capped certification summary score falls in."""
    if score < 10.0:
        return "watch"
    if score < 80.3:
        return "medium"
    if score < 96.2:
        return "critical"
    return "high"
