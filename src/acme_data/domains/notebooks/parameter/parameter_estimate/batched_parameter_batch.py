"""Batched parameter batches: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.bundle.batched_notebook_batch import batched_notebook_batch_weight
from acme_data.domains.notebooks.notebook.bundle.notebook_forecast import NotebookForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedParameterBatchStatus(StrEnum):
    """Where a batched parameter batch is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedParameterBatch:
    """The record of a batched parameter batch and its current status."""

    code: str
    title: str
    name: str
    grace_days: int
    margin: float
    owner_id: str
    bytes_scanned: int
    contact_email: str
    region: str
    status: BatchedParameterBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedParameterBatchStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedParameterBatchStatus) -> bool:
        match self.status:
            case BatchedParameterBatchStatus.NEW:
                return next_ == BatchedParameterBatchStatus.FAILED
            case BatchedParameterBatchStatus.QUEUED:
                match next_:
                    case BatchedParameterBatchStatus.FAILED:
                        return True
                return False
            case BatchedParameterBatchStatus.RUNNING:
                return next_ == BatchedParameterBatchStatus.DONE or next_ == BatchedParameterBatchStatus.FAILED
            case BatchedParameterBatchStatus.DONE:
                return next_ == BatchedParameterBatchStatus.FAILED
        return False

    def move_to(self, next_: BatchedParameterBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched parameter batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_exposure(self) -> float:
        return round(float(self.grace_days) * self.margin, 2)

    def copy(self) -> BatchedParameterBatch:
        return BatchedParameterBatch(
            code=self.code,
            title=self.title,
            name=self.name,
            grace_days=self.grace_days,
            margin=self.margin,
            owner_id=self.owner_id,
            bytes_scanned=self.bytes_scanned,
            contact_email=self.contact_email,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_parameter_batch(code: str, title: str) -> BatchedParameterBatch:
    """Starts a batched parameter batch in status new."""
    return BatchedParameterBatch(
        code=code,
        title=title,
        name="",
        grace_days=0,
        margin=0.0,
        owner_id="",
        bytes_scanned=0,
        contact_email="",
        region="",
        status=BatchedParameterBatchStatus.NEW,
    )


class BatchedParameterBatchRule(Protocol):
    """A rule a batched parameter batch must pass. Check returns its problems, or none."""

    def check(self, item: BatchedParameterBatch) -> list[str]: ...


@dataclass
class BatchedParameterBatchAllowedNameRule:
    allowed: list[str]

    def check(self, item: BatchedParameterBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class BatchedParameterBatchCodeLengthRule:
    max_length: int

    def check(self, item: BatchedParameterBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedParameterBatchOwnerIdLengthRule:
    max_length: int

    def check(self, item: BatchedParameterBatch) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedParameterBatchTitleLengthRule:
    max_length: int

    def check(self, item: BatchedParameterBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedParameterBatchValidator:
    """Runs every rule of a batched parameter batch."""

    rules: list[BatchedParameterBatchRule]

    def validate(self, item: BatchedParameterBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedParameterBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedParameterBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_parameter_batch_validator() -> BatchedParameterBatchValidator:
    return BatchedParameterBatchValidator(
        rules=[BatchedParameterBatchAllowedNameRule(allowed=[]), BatchedParameterBatchCodeLengthRule(max_length=16), BatchedParameterBatchOwnerIdLengthRule(max_length=255), BatchedParameterBatchTitleLengthRule(max_length=86400)],
    )


class BatchedParameterBatchStore(Protocol):
    """Keeps batched parameter batches by code."""

    def find(self, code: str) -> BatchedParameterBatch | None: ...

    def save(self, item: BatchedParameterBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedParameterBatch]: ...


@dataclass
class MemoryBatchedParameterBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedParameterBatch]
    order: list[str]

    def find(self, code: str) -> BatchedParameterBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedParameterBatch) -> None:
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

    def list(self) -> list[BatchedParameterBatch]:
        out: list[BatchedParameterBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_parameter_batch_store() -> BatchedParameterBatchStore:
    return MemoryBatchedParameterBatchStore(items={}, order=[])


@dataclass
class CachedBatchedParameterBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedParameterBatchStore
    entries: dict[str, BatchedParameterBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedParameterBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedParameterBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedParameterBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedParameterBatch]:
        return self.inner.list()


def new_cached_batched_parameter_batch_store(
    inner: MemoryBatchedParameterBatchStore,
    ttl: int,
    clock: Clock,
) -> BatchedParameterBatchStore:
    return CachedBatchedParameterBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedParameterBatchQuery:
    """Selects batched parameter batches. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedParameterBatch) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedParameterBatch]) -> list[BatchedParameterBatch]:
        matched: list[BatchedParameterBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_parameter_batches(
    store: BatchedParameterBatchStore,
    query: BatchedParameterBatchQuery,
) -> list[BatchedParameterBatch]:
    return query.apply(store.list())


@dataclass
class BatchedParameterBatchReport:
    """Totals of batched parameter batches by region."""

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


def build_batched_parameter_batch_report(
    title: str,
    items: list[BatchedParameterBatch],
    clock: Clock,
) -> BatchedParameterBatchReport:
    groups: dict[str, list[BatchedParameterBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedParameterBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return BatchedParameterBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedParameterBatchService:
    """Moves batched parameter batches through their life cycle and keeps a journal of what it did."""

    store: BatchedParameterBatchStore
    validator: BatchedParameterBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched parameter batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedParameterBatchStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched parameter batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedParameterBatchStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_batched_parameter_batch_service(
    store: BatchedParameterBatchStore,
    clock: Clock,
) -> BatchedParameterBatchService:
    return BatchedParameterBatchService(
        store=store,
        validator=default_batched_parameter_batch_validator(),
        clock=clock,
        journal=[],
    )


def batched_parameter_batch_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_batched_parameter_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-parameter-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_notebook_forecasts_for_batch(items: list[NotebookForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_batched_parameter_batches_from_forecast(items: list[NotebookForecast]) -> list[BatchedParameterBatch]:
    out: list[BatchedParameterBatch] = []
    for item in items:
        derived = new_batched_parameter_batch(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_batched_parameter_batch(item: BatchedParameterBatch) -> float:
    return batched_notebook_batch_weight(1, True)
