"""Idle cluster quotas: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterQuotaStatus(StrEnum):
    """Where a idle cluster quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IdleClusterQuota:
    """A idle cluster quota. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    archived: bool
    capacity: int
    dataset_id: str
    source: str
    active: bool
    batch_size: int
    name: str
    region: str
    status: IdleClusterQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterQuotaStatus) -> bool:
        match self.status:
            case IdleClusterQuotaStatus.DRAFT:
                return next_ == IdleClusterQuotaStatus.ACTIVE or next_ == IdleClusterQuotaStatus.SUSPENDED
            case IdleClusterQuotaStatus.PENDING:
                match next_:
                    case IdleClusterQuotaStatus.ACTIVE:
                        return True
                return False
            case IdleClusterQuotaStatus.ACTIVE:
                return next_ == IdleClusterQuotaStatus.SUSPENDED
            case IdleClusterQuotaStatus.SUSPENDED:
                return next_ == IdleClusterQuotaStatus.CLOSED
        return False

    def move_to(self, next_: IdleClusterQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(float(self.capacity) + float(self.batch_size), 2)

    def copy(self) -> IdleClusterQuota:
        return IdleClusterQuota(
            code=self.code,
            label=self.label,
            column=self.column,
            archived=self.archived,
            capacity=self.capacity,
            dataset_id=self.dataset_id,
            source=self.source,
            active=self.active,
            batch_size=self.batch_size,
            name=self.name,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_idle_cluster_quota(code: str, label: str) -> IdleClusterQuota:
    """Starts a idle cluster quota in status draft."""
    return IdleClusterQuota(
        code=code,
        label=label,
        column="",
        archived=False,
        capacity=0,
        dataset_id="",
        source="",
        active=False,
        batch_size=0,
        name="",
        region="",
        status=IdleClusterQuotaStatus.DRAFT,
    )


class IdleClusterQuotaRule(Protocol):
    """A rule a idle cluster quota must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterQuota) -> list[str]: ...


@dataclass
class IdleClusterQuotaDatasetIdLengthRule:
    max_length: int

    def check(self, item: IdleClusterQuota) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterQuotaColumnLengthRule:
    max_length: int

    def check(self, item: IdleClusterQuota) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterQuotaRequiredDatasetIdRule:
    message: str

    def check(self, item: IdleClusterQuota) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterQuotaRequiredColumnRule:
    message: str

    def check(self, item: IdleClusterQuota) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterQuotaBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterQuota) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterQuotaLabelLengthRule:
    max_length: int

    def check(self, item: IdleClusterQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterQuotaValidator:
    """Runs every rule of a idle cluster quota."""

    rules: list[IdleClusterQuotaRule]

    def validate(self, item: IdleClusterQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_quota_validator() -> IdleClusterQuotaValidator:
    return IdleClusterQuotaValidator(
        rules=[IdleClusterQuotaDatasetIdLengthRule(max_length=16), IdleClusterQuotaColumnLengthRule(max_length=86400), IdleClusterQuotaRequiredDatasetIdRule(message="idle cluster quota needs a value"), IdleClusterQuotaRequiredColumnRule(message="idle cluster quota needs an entry"), IdleClusterQuotaBatchSizeRangeRule(min=1000, max=3600), IdleClusterQuotaLabelLengthRule(max_length=80)],
    )


class IdleClusterQuotaStore(Protocol):
    """Keeps idle cluster quotas by code."""

    def find(self, code: str) -> IdleClusterQuota | None: ...

    def save(self, item: IdleClusterQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterQuota]: ...


@dataclass
class MemoryIdleClusterQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterQuota]
    order: list[str]

    def find(self, code: str) -> IdleClusterQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterQuota) -> None:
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

    def list(self) -> list[IdleClusterQuota]:
        out: list[IdleClusterQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_quota_store() -> IdleClusterQuotaStore:
    return MemoryIdleClusterQuotaStore(items={}, order=[])


@dataclass
class CachedIdleClusterQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterQuotaStore
    entries: dict[str, IdleClusterQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterQuota]:
        return self.inner.list()


def new_cached_idle_cluster_quota_store(
    inner: MemoryIdleClusterQuotaStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterQuotaStore:
    return CachedIdleClusterQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterQuotaQuery:
    """Selects idle cluster quotas. Empty fields match all."""

    source: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterQuota]) -> list[IdleClusterQuota]:
        matched: list[IdleClusterQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_quotas(store: IdleClusterQuotaStore, query: IdleClusterQuotaQuery) -> list[IdleClusterQuota]:
    return query.apply(store.list())


@dataclass
class IdleClusterQuotaReport:
    """Totals of idle cluster quotas by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_idle_cluster_quota_report(
    title: str,
    items: list[IdleClusterQuota],
    clock: Clock,
) -> IdleClusterQuotaReport:
    groups: dict[str, list[IdleClusterQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return IdleClusterQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterQuotaWorkflow:
    """Moves idle cluster quotas through their life cycle and keeps a journal of what it did."""

    store: IdleClusterQuotaStore
    validator: IdleClusterQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterQuotaStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterQuotaStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_idle_cluster_quota_workflow(store: IdleClusterQuotaStore, clock: Clock) -> IdleClusterQuotaWorkflow:
    return IdleClusterQuotaWorkflow(
        store=store,
        validator=default_idle_cluster_quota_validator(),
        clock=clock,
        journal=[],
    )


def normalize_idle_cluster_quota_code(code: str) -> str:
    """Puts a idle cluster quota code in its canonical ICQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICQ-"):
        return clean
    return f"ICQ-{clean.replace(' ', '-')}"


def idle_cluster_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def idle_cluster_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
