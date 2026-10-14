"""Primary query cost batches: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryQueryCostBatchStatus(StrEnum):
    """Where a primary query cost batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryQueryCostBatch:
    """One primary query cost batch, with what the planners need to act on it."""

    code: str
    label: str
    drift: float
    version: int
    visible: bool
    tags: list[str]
    retries: int
    timezone: str
    expires_at: int
    status: PrimaryQueryCostBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryCostBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryCostBatchStatus) -> bool:
        match self.status:
            case PrimaryQueryCostBatchStatus.IDLE:
                match next_:
                    case PrimaryQueryCostBatchStatus.READY:
                        return True
                return False
            case PrimaryQueryCostBatchStatus.WARMING:
                return next_ == PrimaryQueryCostBatchStatus.READY
            case PrimaryQueryCostBatchStatus.READY:
                match next_:
                    case PrimaryQueryCostBatchStatus.DRAINING | PrimaryQueryCostBatchStatus.STOPPED:
                        return True
                return False
            case PrimaryQueryCostBatchStatus.DRAINING:
                return next_ == PrimaryQueryCostBatchStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryQueryCostBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query cost batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.retries) + float(self.version), 2)

    def copy(self) -> PrimaryQueryCostBatch:
        return PrimaryQueryCostBatch(
            code=self.code,
            label=self.label,
            drift=self.drift,
            version=self.version,
            visible=self.visible,
            tags=self.tags,
            retries=self.retries,
            timezone=self.timezone,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_query_cost_batch(code: str, label: str) -> PrimaryQueryCostBatch:
    """Starts a primary query cost batch in status idle."""
    return PrimaryQueryCostBatch(
        code=code,
        label=label,
        drift=0.0,
        version=0,
        visible=False,
        tags=[],
        retries=0,
        timezone="",
        expires_at=0,
        status=PrimaryQueryCostBatchStatus.IDLE,
    )


class PrimaryQueryCostBatchRule(Protocol):
    """A rule a primary query cost batch must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryCostBatch) -> list[str]: ...


@dataclass
class PrimaryQueryCostBatchTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PrimaryQueryCostBatch) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PrimaryQueryCostBatchCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryCostBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryCostBatchRequiredLabelRule:
    message: str

    def check(self, item: PrimaryQueryCostBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostBatchExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQueryCostBatch) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryQueryCostBatchRequiredTimezoneRule:
    message: str

    def check(self, item: PrimaryQueryCostBatch) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostBatchRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQueryCostBatch) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryQueryCostBatchValidator:
    """Runs every rule of a primary query cost batch."""

    rules: list[PrimaryQueryCostBatchRule]

    def validate(self, item: PrimaryQueryCostBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQueryCostBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryCostBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_cost_batch_validator() -> PrimaryQueryCostBatchValidator:
    return PrimaryQueryCostBatchValidator(
        rules=[PrimaryQueryCostBatchTagsLimitRule(max_count=64, banned=["lenient"]), PrimaryQueryCostBatchCodeLengthRule(max_length=255), PrimaryQueryCostBatchRequiredLabelRule(message="primary query cost batch needs an entry"), PrimaryQueryCostBatchExpiresAtRangeRule(min=16, max=64), PrimaryQueryCostBatchRequiredTimezoneRule(message="primary query cost batch needs an entry"), PrimaryQueryCostBatchRetriesRangeRule(min=255, max=255)],
    )


class PrimaryQueryCostBatchStore(Protocol):
    """Keeps primary query cost batches by code."""

    def find(self, code: str) -> PrimaryQueryCostBatch | None: ...

    def save(self, item: PrimaryQueryCostBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryQueryCostBatch]: ...


@dataclass
class MemoryPrimaryQueryCostBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryQueryCostBatch]
    order: list[str]

    def find(self, code: str) -> PrimaryQueryCostBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryQueryCostBatch) -> None:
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

    def list(self) -> list[PrimaryQueryCostBatch]:
        out: list[PrimaryQueryCostBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_query_cost_batch_store() -> PrimaryQueryCostBatchStore:
    return MemoryPrimaryQueryCostBatchStore(items={}, order=[])


@dataclass
class CachedPrimaryQueryCostBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryQueryCostBatchStore
    entries: dict[str, PrimaryQueryCostBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryQueryCostBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryQueryCostBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryQueryCostBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryQueryCostBatch]:
        return self.inner.list()


def new_cached_primary_query_cost_batch_store(
    inner: MemoryPrimaryQueryCostBatchStore,
    ttl: int,
    clock: Clock,
) -> PrimaryQueryCostBatchStore:
    return CachedPrimaryQueryCostBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryQueryCostBatchQuery:
    """Selects primary query cost batches. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryQueryCostBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryQueryCostBatch]) -> list[PrimaryQueryCostBatch]:
        matched: list[PrimaryQueryCostBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_query_cost_batches(
    store: PrimaryQueryCostBatchStore,
    query: PrimaryQueryCostBatchQuery,
) -> list[PrimaryQueryCostBatch]:
    return query.apply(store.list())


@dataclass
class PrimaryQueryCostBatchReport:
    """Totals of primary query cost batches by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_primary_query_cost_batch_report(
    title: str,
    items: list[PrimaryQueryCostBatch],
    clock: Clock,
) -> PrimaryQueryCostBatchReport:
    groups: dict[str, list[PrimaryQueryCostBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryQueryCostBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return PrimaryQueryCostBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryQueryCostBatchDesk:
    """Moves primary query cost batches through their life cycle and keeps a journal of what it did."""

    store: PrimaryQueryCostBatchStore
    validator: PrimaryQueryCostBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query cost batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryQueryCostBatchStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query cost batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryQueryCostBatchStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_query_cost_batch_desk(store: PrimaryQueryCostBatchStore, clock: Clock) -> PrimaryQueryCostBatchDesk:
    return PrimaryQueryCostBatchDesk(
        store=store,
        validator=default_primary_query_cost_batch_validator(),
        clock=clock,
        journal=[],
    )


def probe_primary_query_cost_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-query-cost-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_query_cost_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_query_cost_batch(score: float) -> str:
    """Names the band a primary query cost batch score falls in."""
    if score < 10.3:
        return "high"
    if score < 32.0:
        return "ok"
    if score < 71.5:
        return "elevated"
    return "medium"
