"""Batched view milestones: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedViewMilestoneStatus(StrEnum):
    """Where a batched view milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedViewMilestone:
    """One batched view milestone, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    accuracy: float
    column: str
    rate: float
    archived: bool
    contact_email: str
    dataset_id: str
    status: BatchedViewMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedViewMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedViewMilestoneStatus) -> bool:
        match self.status:
            case BatchedViewMilestoneStatus.PROPOSED:
                return next_ == BatchedViewMilestoneStatus.APPROVED or next_ == BatchedViewMilestoneStatus.REJECTED
            case BatchedViewMilestoneStatus.APPROVED:
                return next_ == BatchedViewMilestoneStatus.WITHDRAWN
            case BatchedViewMilestoneStatus.REJECTED:
                return next_ == BatchedViewMilestoneStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedViewMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched view milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(self.accuracy + self.rate, 2)

    def copy(self) -> BatchedViewMilestone:
        return BatchedViewMilestone(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            column=self.column,
            rate=self.rate,
            archived=self.archived,
            contact_email=self.contact_email,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_view_milestone(code: str, label: str) -> BatchedViewMilestone:
    """Starts a batched view milestone in status proposed."""
    return BatchedViewMilestone(
        code=code,
        label=label,
        reviewer="",
        accuracy=0.0,
        column="",
        rate=0.0,
        archived=False,
        contact_email="",
        dataset_id="",
        status=BatchedViewMilestoneStatus.PROPOSED,
    )


class BatchedViewMilestoneRule(Protocol):
    """A rule a batched view milestone must pass. Check returns its problems, or none."""

    def check(self, item: BatchedViewMilestone) -> list[str]: ...


@dataclass
class BatchedViewMilestoneArchivedGuardRule:
    limit: float

    def check(self, item: BatchedViewMilestone) -> list[str]:
        if item.archived and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while archived"]
        return []


@dataclass
class BatchedViewMilestoneRequiredLabelRule:
    message: str

    def check(self, item: BatchedViewMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewMilestoneAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: BatchedViewMilestone) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedViewMilestoneRequiredCodeRule:
    message: str

    def check(self, item: BatchedViewMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewMilestoneValidator:
    """Runs every rule of a batched view milestone."""

    rules: list[BatchedViewMilestoneRule]

    def validate(self, item: BatchedViewMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedViewMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedViewMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_view_milestone_validator() -> BatchedViewMilestoneValidator:
    return BatchedViewMilestoneValidator(
        rules=[BatchedViewMilestoneArchivedGuardRule(limit=5.9), BatchedViewMilestoneRequiredLabelRule(message="batched view milestone needs this field"), BatchedViewMilestoneAccuracyRangeRule(min=6.7, max=4250.2), BatchedViewMilestoneRequiredCodeRule(message="batched view milestone needs a value")],
    )


class BatchedViewMilestoneStore(Protocol):
    """Keeps batched view milestones by code."""

    def find(self, code: str) -> BatchedViewMilestone | None: ...

    def save(self, item: BatchedViewMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedViewMilestone]: ...


@dataclass
class MemoryBatchedViewMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedViewMilestone]
    order: list[str]

    def find(self, code: str) -> BatchedViewMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedViewMilestone) -> None:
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

    def list(self) -> list[BatchedViewMilestone]:
        out: list[BatchedViewMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_view_milestone_store() -> BatchedViewMilestoneStore:
    return MemoryBatchedViewMilestoneStore(items={}, order=[])


@dataclass
class CachedBatchedViewMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedViewMilestoneStore
    entries: dict[str, BatchedViewMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedViewMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedViewMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedViewMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedViewMilestone]:
        return self.inner.list()


def new_cached_batched_view_milestone_store(
    inner: MemoryBatchedViewMilestoneStore,
    ttl: int,
    clock: Clock,
) -> BatchedViewMilestoneStore:
    return CachedBatchedViewMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedViewMilestoneQuery:
    """Selects batched view milestones. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedViewMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedViewMilestone]) -> list[BatchedViewMilestone]:
        matched: list[BatchedViewMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_view_milestones(
    store: BatchedViewMilestoneStore,
    query: BatchedViewMilestoneQuery,
) -> list[BatchedViewMilestone]:
    return query.apply(store.list())


@dataclass
class BatchedViewMilestoneReport:
    """Totals of batched view milestones by label."""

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


def build_batched_view_milestone_report(
    title: str,
    items: list[BatchedViewMilestone],
    clock: Clock,
) -> BatchedViewMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return BatchedViewMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedViewMilestoneCoordinator:
    """Moves batched view milestones through their life cycle and keeps a journal of what it did."""

    store: BatchedViewMilestoneStore
    validator: BatchedViewMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedViewMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedViewMilestoneStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_batched_view_milestone_coordinator(
    store: BatchedViewMilestoneStore,
    clock: Clock,
) -> BatchedViewMilestoneCoordinator:
    return BatchedViewMilestoneCoordinator(
        store=store,
        validator=default_batched_view_milestone_validator(),
        clock=clock,
        journal=[],
    )


def batched_view_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_batched_view_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-view-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_view_milestone_code(code: str) -> str:
    """Puts a batched view milestone code in its canonical BVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BVM-"):
        return clean
    return f"BVM-{clean.replace(' ', '-')}"


def merge_batched_view_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
