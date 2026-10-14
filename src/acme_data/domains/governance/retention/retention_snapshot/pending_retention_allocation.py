"""Pending retention allocations: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingRetentionAllocationStatus(StrEnum):
    """Where a pending retention allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingRetentionAllocation:
    """A pending retention allocation. Its code is unique within a tenant."""

    code: str
    label: str
    category: str
    currency: str
    watermark: int
    job_id: str
    weight: float
    archived: bool
    revision: int
    description: str
    status: PendingRetentionAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingRetentionAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingRetentionAllocationStatus) -> bool:
        match self.status:
            case PendingRetentionAllocationStatus.CREATED:
                match next_:
                    case PendingRetentionAllocationStatus.VALIDATED | PendingRetentionAllocationStatus.RETIRED:
                        return True
                return False
            case PendingRetentionAllocationStatus.VALIDATED:
                return next_ == PendingRetentionAllocationStatus.PUBLISHED
            case PendingRetentionAllocationStatus.PUBLISHED:
                match next_:
                    case PendingRetentionAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingRetentionAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending retention allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.revision) * self.weight, 2)

    def copy(self) -> PendingRetentionAllocation:
        return PendingRetentionAllocation(
            code=self.code,
            label=self.label,
            category=self.category,
            currency=self.currency,
            watermark=self.watermark,
            job_id=self.job_id,
            weight=self.weight,
            archived=self.archived,
            revision=self.revision,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_retention_allocation(code: str, label: str) -> PendingRetentionAllocation:
    """Starts a pending retention allocation in status created."""
    return PendingRetentionAllocation(
        code=code,
        label=label,
        category="",
        currency="",
        watermark=0,
        job_id="",
        weight=0.0,
        archived=False,
        revision=0,
        description="",
        status=PendingRetentionAllocationStatus.CREATED,
    )


class PendingRetentionAllocationRule(Protocol):
    """A rule a pending retention allocation must pass. Check returns its problems, or none."""

    def check(self, item: PendingRetentionAllocation) -> list[str]: ...


@dataclass
class PendingRetentionAllocationCodePrefixRule:
    prefix: str

    def check(self, item: PendingRetentionAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingRetentionAllocationAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PendingRetentionAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class PendingRetentionAllocationCategoryLengthRule:
    max_length: int

    def check(self, item: PendingRetentionAllocation) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRetentionAllocationCodeLengthRule:
    max_length: int

    def check(self, item: PendingRetentionAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRetentionAllocationLabelLengthRule:
    max_length: int

    def check(self, item: PendingRetentionAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRetentionAllocationValidator:
    """Runs every rule of a pending retention allocation."""

    rules: list[PendingRetentionAllocationRule]

    def validate(self, item: PendingRetentionAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingRetentionAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingRetentionAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_retention_allocation_validator() -> PendingRetentionAllocationValidator:
    return PendingRetentionAllocationValidator(
        rules=[PendingRetentionAllocationCodePrefixRule(prefix="OPS"), PendingRetentionAllocationAllowedLabelRule(allowed=["capped", "seasonal", "default"]), PendingRetentionAllocationCategoryLengthRule(max_length=86400), PendingRetentionAllocationCodeLengthRule(max_length=1000), PendingRetentionAllocationLabelLengthRule(max_length=80)],
    )


class PendingRetentionAllocationStore(Protocol):
    """Keeps pending retention allocations by code."""

    def find(self, code: str) -> PendingRetentionAllocation | None: ...

    def save(self, item: PendingRetentionAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingRetentionAllocation]: ...


@dataclass
class MemoryPendingRetentionAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingRetentionAllocation]
    order: list[str]

    def find(self, code: str) -> PendingRetentionAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingRetentionAllocation) -> None:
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

    def list(self) -> list[PendingRetentionAllocation]:
        out: list[PendingRetentionAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_retention_allocation_store() -> PendingRetentionAllocationStore:
    return MemoryPendingRetentionAllocationStore(items={}, order=[])


@dataclass
class CachedPendingRetentionAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingRetentionAllocationStore
    entries: dict[str, PendingRetentionAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingRetentionAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingRetentionAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingRetentionAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingRetentionAllocation]:
        return self.inner.list()


def new_cached_pending_retention_allocation_store(
    inner: MemoryPendingRetentionAllocationStore,
    ttl: int,
    clock: Clock,
) -> PendingRetentionAllocationStore:
    return CachedPendingRetentionAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingRetentionAllocationQuery:
    """Selects pending retention allocations. Empty fields match all."""

    category: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingRetentionAllocation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingRetentionAllocation]) -> list[PendingRetentionAllocation]:
        matched: list[PendingRetentionAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_retention_allocations(
    store: PendingRetentionAllocationStore,
    query: PendingRetentionAllocationQuery,
) -> list[PendingRetentionAllocation]:
    return query.apply(store.list())


@dataclass
class PendingRetentionAllocationReport:
    """Totals of pending retention allocations by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_pending_retention_allocation_report(
    title: str,
    items: list[PendingRetentionAllocation],
    clock: Clock,
) -> PendingRetentionAllocationReport:
    groups: dict[str, list[PendingRetentionAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingRetentionAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return PendingRetentionAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingRetentionAllocationWorkflow:
    """Moves pending retention allocations through their life cycle and keeps a journal of what it did."""

    store: PendingRetentionAllocationStore
    validator: PendingRetentionAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending retention allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingRetentionAllocationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending retention allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingRetentionAllocationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_pending_retention_allocation_workflow(
    store: PendingRetentionAllocationStore,
    clock: Clock,
) -> PendingRetentionAllocationWorkflow:
    return PendingRetentionAllocationWorkflow(
        store=store,
        validator=default_pending_retention_allocation_validator(),
        clock=clock,
        journal=[],
    )


def pending_retention_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_pending_retention_allocation_code(code: str) -> str:
    """Puts a pending retention allocation code in its canonical PRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRA-"):
        return clean
    return f"PRA-{clean.replace(' ', '-')}"


def classify_pending_retention_allocation(score: float) -> str:
    """Names the band a pending retention allocation score falls in."""
    if score < 19.8:
        return "ok"
    if score < 21.7:
        return "watch"
    if score < 91.9:
        return "low"
    return "elevated"


def pending_retention_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
