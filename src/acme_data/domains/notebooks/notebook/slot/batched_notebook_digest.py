"""Batched notebook digests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedNotebookDigestStatus(StrEnum):
    """Where a batched notebook digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedNotebookDigest:
    """One batched notebook digest, with what the planners need to act on it."""

    code: str
    label: str
    cost: float
    active: bool
    batch_size: int
    region: str
    status: BatchedNotebookDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedNotebookDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedNotebookDigestStatus) -> bool:
        match self.status:
            case BatchedNotebookDigestStatus.NEW:
                return next_ == BatchedNotebookDigestStatus.QUEUED or next_ == BatchedNotebookDigestStatus.FAILED
            case BatchedNotebookDigestStatus.QUEUED:
                match next_:
                    case BatchedNotebookDigestStatus.DONE | BatchedNotebookDigestStatus.FAILED:
                        return True
                return False
            case BatchedNotebookDigestStatus.RUNNING:
                return next_ == BatchedNotebookDigestStatus.DONE or next_ == BatchedNotebookDigestStatus.FAILED
            case BatchedNotebookDigestStatus.DONE:
                return next_ == BatchedNotebookDigestStatus.FAILED
        return False

    def move_to(self, next_: BatchedNotebookDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched notebook digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched notebook digest'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.batch_size) - self.cost, 2)

    def copy(self) -> BatchedNotebookDigest:
        return BatchedNotebookDigest(
            code=self.code,
            label=self.label,
            cost=self.cost,
            active=self.active,
            batch_size=self.batch_size,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_notebook_digest(code: str, label: str) -> BatchedNotebookDigest:
    """Starts a batched notebook digest in status new."""
    return BatchedNotebookDigest(
        code=code,
        label=label,
        cost=0.0,
        active=False,
        batch_size=0,
        region="",
        status=BatchedNotebookDigestStatus.NEW,
    )


class BatchedNotebookDigestRule(Protocol):
    """A rule a batched notebook digest must pass. Check returns its problems, or none."""

    def check(self, item: BatchedNotebookDigest) -> list[str]: ...


@dataclass
class BatchedNotebookDigestCodeLengthRule:
    max_length: int

    def check(self, item: BatchedNotebookDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedNotebookDigestRequiredCodeRule:
    message: str

    def check(self, item: BatchedNotebookDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedNotebookDigestAllowedRegionRule:
    allowed: list[str]

    def check(self, item: BatchedNotebookDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is not allowed"]
        return []


@dataclass
class BatchedNotebookDigestCodePrefixRule:
    prefix: str

    def check(self, item: BatchedNotebookDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedNotebookDigestCostRangeRule:
    min: float
    max: float

    def check(self, item: BatchedNotebookDigest) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class BatchedNotebookDigestValidator:
    """Runs every rule of a batched notebook digest."""

    rules: list[BatchedNotebookDigestRule]

    def validate(self, item: BatchedNotebookDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedNotebookDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedNotebookDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_notebook_digest_validator() -> BatchedNotebookDigestValidator:
    return BatchedNotebookDigestValidator(
        rules=[BatchedNotebookDigestCodeLengthRule(max_length=64), BatchedNotebookDigestRequiredCodeRule(message="batched notebook digest needs an entry"), BatchedNotebookDigestAllowedRegionRule(allowed=[]), BatchedNotebookDigestCodePrefixRule(prefix="REF"), BatchedNotebookDigestCostRangeRule(min=8.3, max=1514.4)],
    )


class BatchedNotebookDigestStore(Protocol):
    """Keeps batched notebook digests by code."""

    def find(self, code: str) -> BatchedNotebookDigest | None: ...

    def save(self, item: BatchedNotebookDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedNotebookDigest]: ...


@dataclass
class MemoryBatchedNotebookDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedNotebookDigest]
    order: list[str]

    def find(self, code: str) -> BatchedNotebookDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedNotebookDigest) -> None:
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

    def list(self) -> list[BatchedNotebookDigest]:
        out: list[BatchedNotebookDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_notebook_digest_store() -> BatchedNotebookDigestStore:
    return MemoryBatchedNotebookDigestStore(items={}, order=[])


@dataclass
class CachedBatchedNotebookDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedNotebookDigestStore
    entries: dict[str, BatchedNotebookDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedNotebookDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedNotebookDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedNotebookDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedNotebookDigest]:
        return self.inner.list()


def new_cached_batched_notebook_digest_store(
    inner: MemoryBatchedNotebookDigestStore,
    ttl: int,
    clock: Clock,
) -> BatchedNotebookDigestStore:
    return CachedBatchedNotebookDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedNotebookDigestQuery:
    """Selects batched notebook digests. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedNotebookDigest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedNotebookDigest]) -> list[BatchedNotebookDigest]:
        matched: list[BatchedNotebookDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_notebook_digests(
    store: BatchedNotebookDigestStore,
    query: BatchedNotebookDigestQuery,
) -> list[BatchedNotebookDigest]:
    return query.apply(store.list())


@dataclass
class BatchedNotebookDigestReport:
    """Totals of batched notebook digests by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_batched_notebook_digest_report(
    title: str,
    items: list[BatchedNotebookDigest],
    clock: Clock,
) -> BatchedNotebookDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return BatchedNotebookDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedNotebookDigestWorkflow:
    """Moves batched notebook digests through their life cycle and keeps a journal of what it did."""

    store: BatchedNotebookDigestStore
    validator: BatchedNotebookDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched notebook digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedNotebookDigestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched notebook digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedNotebookDigestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_batched_notebook_digest_workflow(
    store: BatchedNotebookDigestStore,
    clock: Clock,
) -> BatchedNotebookDigestWorkflow:
    return BatchedNotebookDigestWorkflow(
        store=store,
        validator=default_batched_notebook_digest_validator(),
        clock=clock,
        journal=[],
    )


def normalize_batched_notebook_digest_code(code: str) -> str:
    """Puts a batched notebook digest code in its canonical BND- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BND-"):
        return clean
    return f"BND-{clean.replace(' ', '-')}"


def batched_notebook_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
