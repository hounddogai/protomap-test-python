"""Legacy domain summaries: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class LegacyDomainSummaryStatus(StrEnum):
    """Where a legacy domain summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyDomainSummary:
    """The record of a legacy domain summary and its current status."""

    code: str
    label: str
    owner_id: str
    channel: str
    retries: int
    capacity: int
    feature_name: str
    score: float
    null_ratio: float
    segment: str
    status: LegacyDomainSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDomainSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyDomainSummaryStatus) -> bool:
        match self.status:
            case LegacyDomainSummaryStatus.NEW:
                match next_:
                    case LegacyDomainSummaryStatus.QUEUED:
                        return True
                return False
            case LegacyDomainSummaryStatus.QUEUED:
                return next_ == LegacyDomainSummaryStatus.RUNNING
            case LegacyDomainSummaryStatus.RUNNING:
                return next_ == LegacyDomainSummaryStatus.DONE or next_ == LegacyDomainSummaryStatus.FAILED
            case LegacyDomainSummaryStatus.DONE:
                match next_:
                    case LegacyDomainSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDomainSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy domain summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(self.score - float(self.retries), 2)

    def copy(self) -> LegacyDomainSummary:
        return LegacyDomainSummary(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            channel=self.channel,
            retries=self.retries,
            capacity=self.capacity,
            feature_name=self.feature_name,
            score=self.score,
            null_ratio=self.null_ratio,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_domain_summary(code: str, label: str) -> LegacyDomainSummary:
    """Starts a legacy domain summary in status new."""
    return LegacyDomainSummary(
        code=code,
        label=label,
        owner_id="",
        channel="",
        retries=0,
        capacity=0,
        feature_name="",
        score=0.0,
        null_ratio=0.0,
        segment="",
        status=LegacyDomainSummaryStatus.NEW,
    )


class LegacyDomainSummaryRule(Protocol):
    """A rule a legacy domain summary must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDomainSummary) -> list[str]: ...


@dataclass
class LegacyDomainSummaryRequiredLabelRule:
    message: str

    def check(self, item: LegacyDomainSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDomainSummaryCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyDomainSummary) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class LegacyDomainSummaryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyDomainSummary) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class LegacyDomainSummaryValidator:
    """Runs every rule of a legacy domain summary."""

    rules: list[LegacyDomainSummaryRule]

    def validate(self, item: LegacyDomainSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyDomainSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDomainSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_domain_summary_validator() -> LegacyDomainSummaryValidator:
    return LegacyDomainSummaryValidator(
        rules=[LegacyDomainSummaryRequiredLabelRule(message="legacy domain summary needs a value"), LegacyDomainSummaryCapacityRangeRule(min=1000, max=86400), LegacyDomainSummaryRetriesRangeRule(min=255, max=255)],
    )


class LegacyDomainSummaryStore(Protocol):
    """Keeps legacy domain summaries by code."""

    def find(self, code: str) -> LegacyDomainSummary | None: ...

    def save(self, item: LegacyDomainSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDomainSummary]: ...


@dataclass
class MemoryLegacyDomainSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDomainSummary]
    order: list[str]

    def find(self, code: str) -> LegacyDomainSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDomainSummary) -> None:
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

    def list(self) -> list[LegacyDomainSummary]:
        out: list[LegacyDomainSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_domain_summary_store() -> LegacyDomainSummaryStore:
    return MemoryLegacyDomainSummaryStore(items={}, order=[])


@dataclass
class CachedLegacyDomainSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDomainSummaryStore
    entries: dict[str, LegacyDomainSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDomainSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDomainSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDomainSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDomainSummary]:
        return self.inner.list()


def new_cached_legacy_domain_summary_store(
    inner: MemoryLegacyDomainSummaryStore,
    ttl: int,
    clock: Clock,
) -> LegacyDomainSummaryStore:
    return CachedLegacyDomainSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDomainSummaryQuery:
    """Selects legacy domain summaries. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDomainSummary) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDomainSummary]) -> list[LegacyDomainSummary]:
        matched: list[LegacyDomainSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_domain_summaries(
    store: LegacyDomainSummaryStore,
    query: LegacyDomainSummaryQuery,
) -> list[LegacyDomainSummary]:
    return query.apply(store.list())


@dataclass
class LegacyDomainSummaryCoordinator:
    """Moves legacy domain summaries through their life cycle and keeps a journal of what it did."""

    store: LegacyDomainSummaryStore
    validator: LegacyDomainSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy domain summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDomainSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy domain summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDomainSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_legacy_domain_summary_coordinator(
    store: LegacyDomainSummaryStore,
    clock: Clock,
) -> LegacyDomainSummaryCoordinator:
    return LegacyDomainSummaryCoordinator(
        store=store,
        validator=default_legacy_domain_summary_validator(),
        clock=clock,
        journal=[],
    )


def legacy_domain_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_legacy_domain_summary_code(code: str) -> str:
    """Puts a legacy domain summary code in its canonical LDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDS-"):
        return clean
    return f"LDS-{clean.replace(' ', '-')}"


def legacy_domain_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3393.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3393.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_domain_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
