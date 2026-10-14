"""Tiered tag policy allocations: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredTagPolicyAllocationStatus(StrEnum):
    """Where a tiered tag policy allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredTagPolicyAllocation:
    """One tiered tag policy allocation, with what the planners need to act on it."""

    code: str
    name: str
    approved: bool
    job_id: str
    column: str
    drift: float
    threshold: float
    status: TieredTagPolicyAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTagPolicyAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredTagPolicyAllocationStatus) -> bool:
        match self.status:
            case TieredTagPolicyAllocationStatus.PLANNED:
                match next_:
                    case TieredTagPolicyAllocationStatus.CANCELLED:
                        return True
                return False
            case TieredTagPolicyAllocationStatus.SCHEDULED:
                match next_:
                    case TieredTagPolicyAllocationStatus.IN_PROGRESS | TieredTagPolicyAllocationStatus.COMPLETED:
                        return True
                return False
            case TieredTagPolicyAllocationStatus.IN_PROGRESS:
                return next_ == TieredTagPolicyAllocationStatus.COMPLETED or next_ == TieredTagPolicyAllocationStatus.CANCELLED
            case TieredTagPolicyAllocationStatus.COMPLETED:
                match next_:
                    case TieredTagPolicyAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredTagPolicyAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered tag policy allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered tag policy allocation'} {self.code}"

    def net_load(self) -> float:
        return round(self.threshold * self.drift, 2)

    def copy(self) -> TieredTagPolicyAllocation:
        return TieredTagPolicyAllocation(
            code=self.code,
            name=self.name,
            approved=self.approved,
            job_id=self.job_id,
            column=self.column,
            drift=self.drift,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_tag_policy_allocation(code: str, name: str) -> TieredTagPolicyAllocation:
    """Starts a tiered tag policy allocation in status planned."""
    return TieredTagPolicyAllocation(
        code=code,
        name=name,
        approved=False,
        job_id="",
        column="",
        drift=0.0,
        threshold=0.0,
        status=TieredTagPolicyAllocationStatus.PLANNED,
    )


class TieredTagPolicyAllocationRule(Protocol):
    """A rule a tiered tag policy allocation must pass. Check returns its problems, or none."""

    def check(self, item: TieredTagPolicyAllocation) -> list[str]: ...


@dataclass
class TieredTagPolicyAllocationRequiredJobIdRule:
    message: str

    def check(self, item: TieredTagPolicyAllocation) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredTagPolicyAllocationColumnLengthRule:
    max_length: int

    def check(self, item: TieredTagPolicyAllocation) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTagPolicyAllocationCodePrefixRule:
    prefix: str

    def check(self, item: TieredTagPolicyAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredTagPolicyAllocationJobIdLengthRule:
    max_length: int

    def check(self, item: TieredTagPolicyAllocation) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTagPolicyAllocationDriftRangeRule:
    min: float
    max: float

    def check(self, item: TieredTagPolicyAllocation) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class TieredTagPolicyAllocationValidator:
    """Runs every rule of a tiered tag policy allocation."""

    rules: list[TieredTagPolicyAllocationRule]

    def validate(self, item: TieredTagPolicyAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredTagPolicyAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredTagPolicyAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_tag_policy_allocation_validator() -> TieredTagPolicyAllocationValidator:
    return TieredTagPolicyAllocationValidator(
        rules=[TieredTagPolicyAllocationRequiredJobIdRule(message="tiered tag policy allocation needs a value"), TieredTagPolicyAllocationColumnLengthRule(max_length=3600), TieredTagPolicyAllocationCodePrefixRule(prefix="X"), TieredTagPolicyAllocationJobIdLengthRule(max_length=32), TieredTagPolicyAllocationDriftRangeRule(min=9.7, max=2516.0)],
    )


class TieredTagPolicyAllocationStore(Protocol):
    """Keeps tiered tag policy allocations by code."""

    def find(self, code: str) -> TieredTagPolicyAllocation | None: ...

    def save(self, item: TieredTagPolicyAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredTagPolicyAllocation]: ...


@dataclass
class MemoryTieredTagPolicyAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredTagPolicyAllocation]
    order: list[str]

    def find(self, code: str) -> TieredTagPolicyAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredTagPolicyAllocation) -> None:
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

    def list(self) -> list[TieredTagPolicyAllocation]:
        out: list[TieredTagPolicyAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_tag_policy_allocation_store() -> TieredTagPolicyAllocationStore:
    return MemoryTieredTagPolicyAllocationStore(items={}, order=[])


@dataclass
class CachedTieredTagPolicyAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredTagPolicyAllocationStore
    entries: dict[str, TieredTagPolicyAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredTagPolicyAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredTagPolicyAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredTagPolicyAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredTagPolicyAllocation]:
        return self.inner.list()


def new_cached_tiered_tag_policy_allocation_store(
    inner: MemoryTieredTagPolicyAllocationStore,
    ttl: int,
    clock: Clock,
) -> TieredTagPolicyAllocationStore:
    return CachedTieredTagPolicyAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredTagPolicyAllocationQuery:
    """Selects tiered tag policy allocations. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredTagPolicyAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredTagPolicyAllocation]) -> list[TieredTagPolicyAllocation]:
        matched: list[TieredTagPolicyAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_tag_policy_allocations(
    store: TieredTagPolicyAllocationStore,
    query: TieredTagPolicyAllocationQuery,
) -> list[TieredTagPolicyAllocation]:
    return query.apply(store.list())


@dataclass
class TieredTagPolicyAllocationView:
    """How screens and exports show a tiered tag policy allocation."""

    code: str
    name: str
    approved: str
    job_id: str
    column: str
    drift_text: str
    threshold: str
    status_label: str


def to_tiered_tag_policy_allocation_view(item: TieredTagPolicyAllocation) -> TieredTagPolicyAllocationView:
    return TieredTagPolicyAllocationView(
        code=item.code,
        name=item.name,
        approved=f"{item.approved}",
        job_id=item.job_id,
        column=item.column,
        drift_text=format(item.drift, ".2f"),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_tag_policy_allocation_views(
    items: list[TieredTagPolicyAllocation],
) -> list[TieredTagPolicyAllocationView]:
    views: list[TieredTagPolicyAllocationView] = []
    for item in items:
        views.append(to_tiered_tag_policy_allocation_view(item))
    return views


def sum_tiered_tag_policy_allocation_view(view: TieredTagPolicyAllocationView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_threshold = float(view.threshold)
    return parsed_drift + parsed_threshold


@dataclass
class TieredTagPolicyAllocationReport:
    """Totals of tiered tag policy allocations by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_tiered_tag_policy_allocation_report(
    title: str,
    items: list[TieredTagPolicyAllocation],
    clock: Clock,
) -> TieredTagPolicyAllocationReport:
    groups: dict[str, list[TieredTagPolicyAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredTagPolicyAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return TieredTagPolicyAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredTagPolicyAllocationDesk:
    """Moves tiered tag policy allocations through their life cycle and keeps a journal of what it did."""

    store: TieredTagPolicyAllocationStore
    validator: TieredTagPolicyAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered tag policy allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredTagPolicyAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered tag policy allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredTagPolicyAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_tiered_tag_policy_allocation_desk(
    store: TieredTagPolicyAllocationStore,
    clock: Clock,
) -> TieredTagPolicyAllocationDesk:
    return TieredTagPolicyAllocationDesk(
        store=store,
        validator=default_tiered_tag_policy_allocation_validator(),
        clock=clock,
        journal=[],
    )


def probe_tiered_tag_policy_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-tag-policy-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_tiered_tag_policy_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
