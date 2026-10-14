"""Audit summaries: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AuditSummaryStatus(StrEnum):
    """Where a audit summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AuditSummary:
    """A audit summary as the audit team keeps it."""

    code: str
    title: str
    tags: list[str]
    country: str
    checksum: str
    feature_name: str
    ratio: float
    pinned: bool
    ceiling: float
    active: bool
    duration_minutes: int
    status: AuditSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AuditSummaryStatus) -> bool:
        match self.status:
            case AuditSummaryStatus.DRAFT:
                match next_:
                    case AuditSummaryStatus.ACTIVE | AuditSummaryStatus.SUSPENDED:
                        return True
                return False
            case AuditSummaryStatus.PENDING:
                return next_ == AuditSummaryStatus.CLOSED
            case AuditSummaryStatus.ACTIVE:
                return next_ == AuditSummaryStatus.CLOSED
            case AuditSummaryStatus.SUSPENDED:
                return next_ == AuditSummaryStatus.CLOSED
        return False

    def move_to(self, next_: AuditSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(self.ceiling * float(self.duration_minutes), 2)

    def copy(self) -> AuditSummary:
        return AuditSummary(
            code=self.code,
            title=self.title,
            tags=self.tags,
            country=self.country,
            checksum=self.checksum,
            feature_name=self.feature_name,
            ratio=self.ratio,
            pinned=self.pinned,
            ceiling=self.ceiling,
            active=self.active,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_audit_summary(code: str, title: str) -> AuditSummary:
    """Starts a audit summary in status draft."""
    return AuditSummary(
        code=code,
        title=title,
        tags=[],
        country="",
        checksum="",
        feature_name="",
        ratio=0.0,
        pinned=False,
        ceiling=0.0,
        active=False,
        duration_minutes=0,
        status=AuditSummaryStatus.DRAFT,
    )


class AuditSummaryRule(Protocol):
    """A rule a audit summary must pass. Check returns its problems, or none."""

    def check(self, item: AuditSummary) -> list[str]: ...


@dataclass
class AuditSummaryTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AuditSummary) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AuditSummaryTitleLengthRule:
    max_length: int

    def check(self, item: AuditSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditSummaryRequiredCountryRule:
    message: str

    def check(self, item: AuditSummary) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditSummaryCeilingRangeRule:
    min: float
    max: float

    def check(self, item: AuditSummary) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class AuditSummaryValidator:
    """Runs every rule of a audit summary."""

    rules: list[AuditSummaryRule]

    def validate(self, item: AuditSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_summary_validator() -> AuditSummaryValidator:
    return AuditSummaryValidator(
        rules=[AuditSummaryTagsLimitRule(max_count=1000, banned=["global", "adaptive"]), AuditSummaryTitleLengthRule(max_length=16), AuditSummaryRequiredCountryRule(message="audit summary needs this field"), AuditSummaryCeilingRangeRule(min=2.8, max=4138.4)],
    )


class AuditSummaryStore(Protocol):
    """Keeps audit summaries by code."""

    def find(self, code: str) -> AuditSummary | None: ...

    def save(self, item: AuditSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditSummary]: ...


@dataclass
class MemoryAuditSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditSummary]
    order: list[str]

    def find(self, code: str) -> AuditSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditSummary) -> None:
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

    def list(self) -> list[AuditSummary]:
        out: list[AuditSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_summary_store() -> AuditSummaryStore:
    return MemoryAuditSummaryStore(items={}, order=[])


@dataclass
class CachedAuditSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditSummaryStore
    entries: dict[str, AuditSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditSummary]:
        return self.inner.list()


def new_cached_audit_summary_store(inner: MemoryAuditSummaryStore, ttl: int, clock: Clock) -> AuditSummaryStore:
    return CachedAuditSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditSummaryQuery:
    """Selects audit summaries. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditSummary) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditSummary]) -> list[AuditSummary]:
        matched: list[AuditSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_summaries(store: AuditSummaryStore, query: AuditSummaryQuery) -> list[AuditSummary]:
    return query.apply(store.list())


@dataclass
class AuditSummaryDesk:
    """Moves audit summaries through their life cycle and keeps a journal of what it did."""

    store: AuditSummaryStore
    validator: AuditSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditSummaryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditSummaryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_audit_summary_desk(store: AuditSummaryStore, clock: Clock) -> AuditSummaryDesk:
    return AuditSummaryDesk(store=store, validator=default_audit_summary_validator(), clock=clock, journal=[])


def probe_audit_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_audit_summary(score: float) -> str:
    """Names the band a audit summary score falls in."""
    if score < 5.0:
        return "high"
    if score < 8.2:
        return "critical"
    return "minimal"
